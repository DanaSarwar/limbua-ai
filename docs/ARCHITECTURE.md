# Limbua AI architecture

A developer map of how the code fits together and where a change belongs.
Setup and normal use are in [README](../README.md); the current state and plan
are in the private project notes.

## Directory map

| Path | Purpose |
| --- | --- |
| `questionnaire/` | Shared application service, the Assisted engine, answer checks, attachments, CLI |
| `ingestion/` | Native Word/Excel readers: the location inventory, answer positions (`slots.py`, shared by the scorecard and learning) and older rule-based field extractors |
| `filling/` | Native Word/Excel writers and temporary review shading |
| `knowledge/` | Loading, eligibility, employees, browsing, controlled maintenance and History |
| `learning/` | Learning after export: compare the engine draft with the exported file, one model request per export, Python checks, suggestions kept in Git-ignored `data/learning/` (`store.py`, checked again before every use) and decided in Knowledge → To review; `contacts.py` turns a changed contact detail into the person's change `holders.py` recognises another colleague written into a contact row and `notes.py` turns an employee's note into suggestions; save through maintenance (the private project notes) |
| `models/` | Typed contracts: Knowledge, questionnaire fields, interpretation, review, processing |
| `web/` | FastAPI adapter, launcher, ONLYOFFICE routes |
| `frontend/` | React/TypeScript/Vite browser app (`src/knowledge/` for browsing, `src/admin/` for maintenance forms) |
| `data/` | `knowledge.json` (only answer source), its generated schema, evidence files, Git-ignored `history/` |
| `.env` (Git-ignored), `.env.example` | This installation's model server and optional data root (`questionnaire/local_settings.py`); the code names no server and no company |
| `evaluation/` | Scorecard tool and answer keys for measuring accuracy (never read by the app) |
| `examples/` | Blank and filled reference questionnaires of the company in the data root |
| `scripts/` | Rendering, inspection, schema export, ONLYOFFICE start, setup check (`check_setup`), the fictional demo company (`demo_company/`: Knowledge, source PDFs, questionnaires and keys) |
| `tests/`, `frontend/tests/` | Automated regressions |
| `main.py`, `run_web.py` | Entry points for the CLI and the local web app |

## Runtime flow

```text
browser: file -> setup suggestion (setup_suggestion.py: company and product
         quoted from the form) -> products + responding company + optional signer
CLI: file + richer developer overrides
        |
questionnaire/service.py
  1. resolve context: setup_roles picks the respondent's profile and the
     product's maker; entities, site, product, customer, signer, today's date
  2. compile eligible Knowledge answers (approved, current, in scope); with
     several products, once per product context, merged by
     assistant_knowledge.merge_product_candidates (equal answers once, others
     as `id@product`; answer_checks.mixed_products_issue keeps them apart)
  3. inventory the native file: text sources, answer targets, regions
  4. Assisted engine: the model understands the form and proposes Knowledge IDs
  5. Python validates every proposal and writes private provisional drafts
  6. sourced review rows (DocumentField + FieldMatch + exact values)
        |
browser review (question list or ONLYOFFICE) -> explicit approval
        |
export_reviewed_questionnaire -> native writer -> new file (+ chosen attachments)
```

Preparation never writes a customer file. Export uses only the reviewed
decisions and never rematches. The CLI (`run_assisted_questionnaire`) writes an
explicitly unreviewed developer draft through the same writers.

## The Assisted engine (v0.9.8, to be replaced in Phase 2)

Three model requests share one deadline (350 s by default, 360 s maximum):

1. **Propose:** a compact document view (visible text, row layout, location
   index), page pictures, all eligible answers and their fact details
   (`fact_context`). Since v0.9.9 the raw XML and the full Knowledge handbook are
   no longer sent, which roughly halves request size. The model returns question
   records: native locations, requested meaning and grounded answer IDs.
   A form with more than 250 answer locations is proposed in up to 4 parts that
   run at the same time. Each part reads the whole document but writes only the
   questions that start in its own regions (plus a 2-region margin to finish a
   question), so no reply is cut off by the output limit. At most
   `LIMBUA_MODEL_MAX_PARALLEL` requests run at the same time (default 4).
2. **Inspect and correct:** the same context plus a report on the actual private
   draft. The model returns edits to open question records (held, rejected or
   flagged) and new ones at unused locations. Written answers without a
   blocking/review finding are **locked**: the schema offers no edit slot for
   them and Python ignores edits, removals or overlapping mappings that touch
   them (`agent_correction_locked_question`). A rejected question that mixed
   several questions of one row (two boxes with the same caption, or boxes with
   a text cell: `discovery.MIXED_ROW_REJECTIONS`) holds no locations, so the
   model can remove it and map each part as its own question.
   So that large forms fit the context window, the report sends full evidence
   only for questions the model must decide. Locked answers, unanswered and
   misplaced questions are summarised (id, label, status, mapping, value,
   finding reasons, chosen answer IDs); the full document and Knowledge stay in
   every request.
3. **Verify:** one verdict per proposed field, bound to the exact draft plan.
   Each batch of 25 gets full evidence for its own questions only; the other
   questions are summarised.
   Only confirmed values become suggestions. Once a usable proposal exists,
   correction and verification always run; each request has its own ceiling
   sized to its output (see the time-limit note below), so a slow server makes
   the run longer instead of leaving answers blank.
   Batches that share a request beginning start one after another's reading
   (the first batch alone, the rest once it answers), so they do not push each
   other out of the server's cache. A batch that broke off or ran out of time
   is sent once more (120 s window); answers of a batch that never got a check
   are marked `agent_verification_not_run` ("Not checked") in the review.
   Every verification sees the rendered draft's pages: the whole form, or in
   section mode the pages that print the part's own lines
   (`sections.part_pages`). A check too large with pictures is sent without
   them, with a visible note.

Time follows the work: a model request runs while the server keeps sending
text and stops when it goes quiet (`StreamedOutput.quiet_until`) or at its own
ceiling, sized to its token allowance and the requests writing beside it
(`model_request.request_ceiling`). There is no fixed time per form; one hour per
preparation is only a backstop. Every limit holds even when a network layer
ignores the cancellation (`model_request.within`); the stuck work is abandoned.

Every request is measured before it is sent (`request_budget.py`): a
conservative estimate, and the server's exact token count near the limit. One
that does not fit the window (minus the reply and a 3% margin) is never sent.

**Long forms are read in sections.** When a form's largest request (the
correction) would not fit, the engine first asks the model for the form's
**map**: where each section starts, its title and the Knowledge topics it asks
about (no values are sent). Python then groups whole sections into **parts**
that fit, each with its own window of the form (plus two regions of overlap on
each side), the outline of all section titles and only the Knowledge of its
topics (identity, contacts, signer and product identity are always included;
answers the draft already cites stay visible). Proposal, correction and
verification then run per part, at most four requests at a time. A missing or
uncertain map gives a part *every* topic, never fewer. Forms that fit keep the
whole-form requests unchanged. `LIMBUA_FORCE_SECTIONS=1` forces section mode
for evaluation.

| Module | Role in the current engine |
| --- | --- |
| `document_agent.py` | Orchestrates the three steps and merges corrections |
| `proposal_parts.py` | Cuts a large form into proposal parts at region boundaries and joins their results |
| `request_budget.py` | Measures each request against the model window before sending; refuses one that does not fit |
| `sections.py` | Section mode: the model's map, Knowledge by topic, document windows and section parts |
| `ingestion/docx/form_fields.py` | Old Word FORMTEXT input boxes: found by the reader, filled inside the box by the writer |
| `discovery.py`, `combined_interpretation.py` | One proposal/correction request: prompt, response schema, parsing, local acceptance |
| `discovery_payload.py`, `model_references.py` | Build the document view and translate short S/T/R/K references back to native IDs |
| `assistant_knowledge.py` | Knowledge snapshot, eligible answers and their fact details |
| `document_verification.py` | Final verdict prompt and parsing |
| `document_images.py` | Page pictures through LibreOffice and Poppler on a temporary copy |
| `model_client.py`, `model_request.py`, `model_stream.py` | Connection settings, one bounded request, streaming |

### Reusable checks (keep for the new engine)

| Module | What it checks |
| --- | --- |
| `interpretation.py`, `response_targets.py` | A model mapping uses offered native locations and supported targets, with no overlaps |
| `interpretation.py` (`protected_caption`) | A blank whose own native caption (inline label, cell label, label cell to the left, or best-aligned caption above/below) names a signature, stamp or bank field is never written, whatever label the model cited |
| `answer_checks.py` | Requested answer kind against Knowledge meaning, certificate identity, requested subject (per-product certificates may answer for the supplying company); a name/position/phone/e-mail request needs that detail, a Yes/No never fills a contact column, a name never answers a code or type, "place, date" needs a date, postcode and city follow the label's order over two cells, and a meaning that excludes "the whole X" never answers X |
| `answer_scope.py` | Native contact and quantity scope (for example a Phone column needs a phone) |
| `affirmation.py` | A Yes (never a No) from the model's `yes_quote`: exact words of one text fact, checked to be in the fact and free of limiting words, then a derived Yes that passes every ordinary check |
| `answer_requirements.py`, `answer_components.py` | Compound questions: when the model reads separate requests (`separate_requests`), every requested part needs its own quoted evidence; plan components carry `negative_wording` on the wire (`expected` inside) |
| `answer_planning.py`, `choice_planning.py` | Turn grounded IDs into exact native values and checkbox selections |
| `claim_coverage.py` | Evidence vetoes for declarations. Several were added for single forms; review them in Phase 2 |
| `native_verification.py` | Reopen the written draft and compare it with the plan |
| `document_context.py` | Resolve one named customer from visible text |
| `semantics.py` | Answer-kind vocabulary and text normalization |

## Native reading and writing

`ingestion/inventory.py` dispatches to `ingestion/docx/inventory.py` and
`ingestion/xlsx/inventory.py`. These produce a `DocumentInventory`: every
visible text source, every possible answer target (blank text, label end,
checkbox, cell) and the regions that contain them. They make no question
decisions. `ingestion/docx/text_spans.py` keeps exact character positions across
Word formatting runs, so writes do not break words such as `58`. A checkbox is
named by its own Yes/No/N/A caption also when the caption comes first: "Yes ☐"
in one paragraph, or a cell holding the word "Yes" and a separate checkbox block. Any other word, or a second box, leaves the box unnamed. Typed
boxes follow the same idea: in "Yes ☐ No ☐ N/A ☐" (the line starts with a
caption and ends with a box) each box takes the caption before it; a line that
starts with a box keeps "☐ Yes" reading.

Word content controls (`ingestion/docx/content_controls.py`): controls that
wrap whole cells or body paragraphs are lifted out when a file is opened
(`open_docx_document`) and put back by `save_docx_document`, so readers and
writers see ordinary cells. Text, rich-text and date controls are text targets;
dropdown and combo-box items are choice options. Excel in-cell checkboxes
(`ingestion/xlsx/package.checkbox_coordinates`) are TRUE/FALSE cells whose style
carries Excel's checkbox extension; in a workbook without that extension (a
Google Sheets export) every TRUE/FALSE value cell is a box, captioned by short
text on its right. They are `native_checkbox` targets and are
written as booleans by `filling/xlsx_package.py`. `filling/choices.py` holds the
selection rules both writers share. Before any write, `choice_planning.py` checks
polarity: a negative option ("No", "Not contained", "None", "Free from";
`semantics.is_negative_option`) needs cited facts whose value is No, and a
positive option needs Yes facts. A list that offers Yes and No among other items
("Oui / Yes", "Non / No", "not specified") is answered like a Yes/No pair: only
from a yes/no fact, and never with the other items. When a box group sits in one table column and the
model did not cite that column's heading, `response_targets.add_native_column_heading`
adds the heading the layout shows as context; it never chooses the question or fact.

Every model request starts with the same short system message and the same
JSON start (`company_context`, `document`, `outline`); the step (`stage`,
`inspection`) and the step's rules follow. The model server then reuses its
reading of that shared start for the next step and every verification batch.

Draft writes are read back natively. A paragraph may hold boxes and a written
blank together ("☐ Yes ☐ No … agent: ____"): the paragraph is compared with box
glyphs ignored (box states are checked separately) and its tab segments are not
compared twice. If fields pass alone but clash together, the private draft keeps
them in document order and leaves out each field that would break the kept ones,
so one clash never discards the whole draft. The Knowledge view sent to the model
may hold up to 1.5 model windows of characters (`knowledge_context_limit`); a
form whose whole request does not fit is read in sections with Knowledge by
topic, and every request is measured before sending. `name_part_candidates`
(`questionnaire/assistant_knowledge.py`) adds first/last-name answers for
two-word person names, linked to the same fact.

Customer-only parts: `customer_section_issue` (`questionnaire/answer_checks.py`)
refuses a write when the model marked the question `answered_by=customer`, when
a native customer heading precedes it, or when the document map (section mode)
marked its section `customer` (`DiscoveryResult.customer_target_ids`).

The older rule-based extractors (`ingestion/docx/parser.py`, `text_fields.py`,
`controls.py`, `static_choices.py`, `applicability.py` and the XLSX equivalents)
still serve CLI inspection, section applicability (GFSI skips, organic-only
sections) and some shared types. Phase 2 should decide whether to keep or
remove them.

Writers: `filling/docx_filler.py` and `docx_anchors.py` handle Word text, table
cells, modern, legacy and static checkboxes, and signer lines, while preserving
formatting. `filling/xlsx_filler.py` and `xlsx_package.py` change only the
required worksheet XML and copy every other package part byte for byte.
`review_markup.py` adds temporary green/red shading, and `review_comments.py` the
review notes as native comments (Word comments, Excel notes), to the editable
draft only; both are removed before download (our comments by their "Limbua AI"
author, also after the editor rewrote them as threaded comments).

Supported today: DOCX body tables and paragraphs, native and legacy checkbox
groups, static Yes/No/N/A layouts, Word content controls, inline blanks, and
signer blocks; XLSX on the active worksheet only, including in-cell checkboxes.
Not supported: Word text boxes, headers, footers and nested tables; multi-sheet
Excel and legacy Excel form controls; PDF questionnaires.

## Knowledge

`knowledge/base.py` loads and validates `data/knowledge.json` (contract 2.2.0,
models in `models/knowledge.py`) of the data root (`knowledge/locations.py`:
the project folder, or the folder `LIMBUA_DATA_ROOT` names, such as the
fictional demo company). Knowledge names its own default setup
(`metadata.default_profile`). It also resolves which facts are eligible for a run
context. Loading derives each certificate record's status (and issuer) facts in
memory, under reserved `certification.<record>.*` IDs; they are never stored and
are edited through their certificate. Every dump leaves them out. A fact is eligible only when it is approved, in scope, within its
review date, and backed by non-restricted, issued, unexpired, non-superseded
evidence. `composition.py` builds compound answers (for example addresses) from
atomic facts. `employees.py` resolves the holder of each responsibility: of several current holders, the one used last.

Maintenance: `changes.py` previews validated edits in memory, and
`maintenance.py` saves them atomically with a revision check, a recovery copy
and an attributed History event in `data/history/`. Restoration and confirmed
History deletion use the same lock. `web/admin.py` exposes this to the trusted
local team, and React never writes the JSON. Browsing (`browser.py`, `views.py`)
is a redacted, read-only projection. Details are in
the private project notes.

## Web boundary

`web/app.py` keeps each prepared review server-side under a review ID for two
hours, in memory only. A restart loses open reviews; durable questionnaire-run
History is still missing. The browser sends decisions, never executable plans.
The ordinary request is built by `current_questionnaire_request`, and profile,
customer, market and date overrides are rejected by the upload API.
`web/document_editor.py` and `web/onlyoffice.py` serve the optional editor;
`questionnaire/document_review.py` approves the exact saved file.
The app listens on localhost only.

Model connection: `questionnaire/model_client.py` reads the model server, model
and request style from the Git-ignored `.env` (`.env.example` documents them);
a server may need no key. There is one connection; the browser cannot choose
another or send a key. Keys stay in the launcher process, never in files or
model messages. The endpoint must speak the OpenAI-compatible chat-completions
API with JSON-schema replies; a provider with another API needs its own adapter
in `model_client.py` and `model_request.py`.

## Where a change belongs

| Change | Location |
| --- | --- |
| New approved company fact | `data/knowledge.json`, with evidence, approval, scope and dates |
| New wording for an existing meaning | The matching intent in `data/knowledge.json` |
| New Knowledge field shape | `models/knowledge.py` plus schema regeneration, after an approved migration design |
| New Word/Excel layout support | A focused module under `ingestion/docx/` or `ingestion/xlsx/`, then the writer in `filling/` |
| New answer safety check | `questionnaire/answer_*.py`, written as a reusable rule with a focused test |
| Screen wording or layout | `frontend/src/` (no service rules in components); shared look in `ui/` (tokens, base styles, icons, drawer), the sidebar in `shell/`, Knowledge data and navigation in `knowledge/useKnowledgeData.ts` and `knowledge/navigation.ts` |
| Answer key or scorecard change | `evaluation/`, never used as an answer source |

Before fixing a miss, classify it: ingestion, model interpretation, missing
Knowledge, applicability or writing. Never hide facts in parsers or add
questionnaire-specific production rules.

## Verification

Keep extraction, interpretation, validation, writing and UI tests separate, so
a failure points to its layer. Synthetic fixtures prove behaviour; they do not
prove real-form accuracy. At a checkpoint, run the full Python suite, the
frontend tests and build, render affected outputs, and confirm the inputs are
unchanged.
