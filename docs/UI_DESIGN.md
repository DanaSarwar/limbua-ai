# Limbua AI interface design contract

Current interaction contract, reconciled **2026-10-14**. Questionnaire, Knowledge,
validated local-team editing and knowledge-change History are implemented. Durable
questionnaire-run History and hosting remain planned. Shared employee roles,
one current contact per responsibility, explained confirmation and confirmed deletions are implemented. Delivery
gates belong in the private project notes.

## Visual and interaction direction

A calm, readable employee workspace, not a chatbot. Use the supplied borderless
Limbua AI SVG leaf, restrained teal/green/white/slate, clear typography, accessible
contrast and keyboard focus. Colour must not be the only status signal. Prioritize
desktop (1440 px) and narrow laptops (about 1024 px), with usable smaller layouts.

Long questionnaires need compact rows and clear hierarchy, not large cards for
every atomic field. Long labels/answers must wrap. Keep primary actions distinct,
consistent spacing around help text/downloads, and visible loading/error states.

The brand returns home with a discard warning for unfinished work. Step changes
start at the top of the page. Questionnaire ↔ Knowledge navigation preserves the
current in-memory review; it is not a promise of persistence after reload/restart.
History displays retained knowledge changes; it clearly separates pending run History.

Settings offers English/German and the browser's default signer. **Knowledge**
stays English; supporting sources are **Quellen**, not Belege. German copy should
read naturally. Approved company values/source text are not automatically rewritten
or translated. Dates display/input as **DD.MM.YYYY**, including review-due dates.
Settings shows the **AI API key** status of the one model connection named in
`.env`: configured, missing, or not required. The browser never chooses a model
or endpoint and never takes a key; a missing key shows a banner that explains
how to restart with the key in the terminal. Key presence is informational, not
proof the service accepts it.

Knowledge editing is directly available to the trusted local team. Settings may
record an editor name; otherwise saves use Limbua team. There is no Admin switch,
grant or login prompt. Tailored fact, employee, product and source drafts retain
old/new comparison and explicit permanent saves. Every edit invalidates its
preview; the draft keeps its opening revision. Successful saves refresh
Knowledge/catalog and require a new prepared questionnaire review.

Employee deletion previews its owned records and requires explicit confirmation.
History restoration creates another change after current evidence/date review;
undoing an addition requires confirmation of the deleted records. History deletion
has its own permanent-loss warning, unchecked confirmation and success notification.
It removes the selected entry/recovery copies without changing current knowledge.
No separate testing system or project copy is part of the user flow.

## Layout and wording

**v1.2 (2026-11-28, branch `v1.2`): the interface is being rebuilt screen by screen**
in this order: Knowledge view, questionnaire review (document only), the rest of
Knowledge (editors, person pages, History), then upload, preparing and export.
Colours are the teal and slate theme of v0.9–v1.0, defined once as tokens in
`frontend/src/ui/tokens.css`; shared buttons, fields, chips, tables and drawers live
in `frontend/src/ui/base.css`. Screens not rebuilt yet keep their older styles.

One sidebar is the only navigation: Questionnaire (with the open file or the
preparation time underneath, and an amber dot when a review waits elsewhere),
then Knowledge (Overview, To review with its count, Companies, Sites, Products,
Certificates, People, Documents), and at the bottom History, Advanced and
Settings. The fold button sits beside the logo. Folded, the sidebar keeps only
icons (names as tooltips); it folds by itself during a document review and below
900 px, and folding slides rather than jumps. The logo always starts a new
questionnaire; **Questionnaire** returns to the open work from elsewhere and,
pressed again there, starts a new one (both ask before unfinished work is lost).
Questionnaire pages are centred on the whole window, not beside the sidebar. The questionnaire
steps sit in a slim bar at the top of the questionnaire pages. Settings is a
dialog. The brand returns to the questionnaire with a discard warning for
unfinished work. Pages name their place in one heading; no eyebrow,
slogan or introduction paragraph that only restates the screen. The interface
should explain itself (affordance): anything that looks clickable is clickable,
and plain information does not look like a button. Help text appears only where
it states a real rule (for example what To review excludes from answers), and
longer explanations open on demand (ⓘ popover, Details).

Knowledge lists are a narrow column of names (about 320 px) beside a wide detail
panel; search and filters share one row. Rows show the category only in All
knowledge. A company, site or product entry has **+ Add fact** in its detail
toolbar, which starts the fact form with that subject chosen; the Company header
offers only **+ Add company**. Protected values (bank data) are labelled
**Protected** on the fact itself, never as a warning on the whole entry.

Approve and export uses a checkout layout: the heading with file, products and
responding company on one line; on the left the supporting-file requests; on the right a sticky panel that
ticks off what is ready (document saved; file requests handled), says that the
file is made from exactly the saved document without our colours and comments,
and holds the one **Create reviewed file** button and Back to the document. With
no file requests the panel stands alone in the centre. After export the same panel
shows the downloads (ZIP first when files were requested) and Start a new review.
On the left, **Learn from this questionnaire** reads the employee's changes on its
own (reading saves nothing): one row per change with the suggested and the
employee's answer and the proposal in plain words; proposals to save are ticked,
the rest sit under a collapsed *Not learned* with their reason. *Explain* opens a
note; *Read again with my explanation* asks once more (three readings per
review). **Save N to Knowledge** is the only saving action (the private project notes).

## Questionnaire screens

| Screen | Content | Primary action/rule |
| --- | --- | --- |
| Start | A large drop zone (a compact file row with type badge, size and Change file once chosen), a **Questionnaire setup** card with product or General questionnaire, further products and responding company, suggestions from the form | One full-width Prepare suggestions button that says what is missing; no separate context screen |
| Preparing | One card: file name, elapsed time, the five stages (done, current, waiting), the current activity, "no file is created yet" and Cancel | Avoid duplicate submission; offer clear failure recovery |
| Review | The questionnaire in the editor with colours and "Limbua AI" comments; one bar above it | Edit in the document; Continue to approval saves the exact file; preserve existing answers |
| Approval/export | Readiness panel, separate attachment checklist, one Create reviewed file button, downloads; after export the Learn panel lists the suggestions (with Explain and Read again) and links to To review, where they are decided; another current holder written into a contact row is saved at once and a small notice says "… is now filled first for …" (undo in History) | Document saved and attachment requests handled before export; no reviewer-name input or extra confirmation |

File size uses KB below 1 MB. Settings starts without a default signer;
the browser remembers a chosen one, and clearing it leaves signer fields blank. Signer data is independent of
the export approval; clicking Create reviewed file confirms the review.
Every new run checks evidence against today's server date and uses that date in
recognized completion fields. Neither date is an input. History records actual
save/export time separately. Historical/test date overrides remain a developer
CLI/service capability, outside the ordinary screen.

The default responding company comes from Knowledge's default setup
(`metadata.default_profile`). When a file is
chosen, one small model request suggests the responding company and the product
from the form itself (for example "W-9 Provided" → the company's US entity). A suggestion
fills only fields the employee has not chosen, always shows its quote ("Suggested
from the form") and offers "Use suggestion" when the field was changed; an
unclear form gets no suggestion. The manufacturer follows the product (its
default maker, or the responding company when it is an approved maker of it);
without a product it is the manufacturer and production site of the default
setup. Once a
product is chosen, "Also about" adds further products (removable chips, up to 8);
a suggestion naming several products fills them all in. Product answers then
appear per product (labelled "Product · answer"), shared answers once. No
profile, market, customer, factory, manufacturer or contact picker appears.
Current contacts are shared across respondents and proposed in the question
rows. Which holder is filled first is decided in Knowledge, never in the UI.
Genuine customer commitments remain manual in ordinary runs. Existing recovery
History remains until a separate Google Drive workflow is implemented.

### Assisted preparation

The upload screen has one **Assisted** workflow, retaining product, responding
company and optional saved signer. It has no processing-mode selector. An older
backend without the three-step document-agent capability requires a restart before processing.
Both review routes use the shared preparation and native writers.

Assisted interprets the questionnaire in context. During preparation show actual
elapsed minutes/seconds and **Cancel**. The live stage list covers reading the
file/company knowledge, proposing answers, inspecting/correcting the provisional
draft, verifying the corrected draft, and preparing review. The three requests
share one time budget, with no guessed percentage or section counters; the timer and actual stage
remain visible. Failed preparation still produces the incomplete-preparation notes. Status polling failures
must not fail the preparation itself. Cancellation
or reset cannot open a late result. The six-minute planning budget is not a
measured speed guarantee. Show the actual prepared mode and incomplete/unsupported
interpretation in review. The model may propose source-grounded fields; only
explicit review decisions authorize final export.
The document guide and question-list review show mapped questions, supported
suggestions, manual questions and unassessed/unsupported candidate locations.
Candidate counts are possible answer locations, not confirmed missed questions.
Structurally valid uncertain questions and unanswered questions remain in the
review list with no automatic value. Good mappings/answers survive omitted or
malformed sibling items. Outstanding work does not start calls beyond the three
steps. An incomplete first pass has its own prominent warning that later steps
do not guarantee full coverage. A failed correction step is reported; only finally confirmed
proposals can reach review. Missing/failed final verification leaves answers blank.
Locations the model calls "not a question" remain in an initially open inspection
list beside the preparation notes in both review routes. Show their human-readable
native location and nearby original text, and an incomplete-preparation warning
even when other candidate locations are all accounted for. Explain that these
exclusions may include real answer blanks; do not call them confirmed decoration
or create answer proposals from them. Inspection happens in the document.
A resolved earlier request error alone must not trigger
an incomplete banner when current coverage has no outstanding work.
If an AI request fails or returns unusable output and no question fields survive,
return to upload with a prominent translated failure message. Keep the selected
file, product, responding company and signer available for an explicit new attempt.
Do not open an empty review, show a completed analysis or interpret the failure as
zero recognised questions. Timeout, service failure, unusable output and capacity
limits have distinct recovery wording. Failed uploads leave no review/output and
their polling state is failed; no automatic retry or model change is made.
Valid partial results remain reviewable with an incomplete warning. A valid
completed reply that identifies no questions retains its separate inspection
warning. Older failed reviews show failure wording rather than zero-mapping
statistics; failed/canceled polling must not display successful stage ticks.
The preparation duration remains visible in both review routes, in minutes and
seconds, as the summary line of a collapsed **Details** section that holds the
actual AI request count and the technical notes. Local page rendering
has its own readable activity. If images cannot be rendered or used by the
provider, explain that native text/structure were supplied and unclear locations
still need review. The timer stops when preparation finishes; editing, saving and export are not
part of this duration. Older backend/demo responses without timing use the
browser's measured request duration. Stage polling is enabled only when the
backend advertises it.
For interrupted results, label the duration "Attempt ended after" rather than
"Prepared in".
Do not promise accuracy/time or silently use an alternative matcher. The offline discovery
adapter includes actual company knowledge and visible questionnaire contents,
including existing answers and selected options, under the developer's explicit
authorization. There is no employee question-text approval step. Mostly empty
templates are the main workflow. Partially filled forms can be read in context;
automatic edits fill only remaining supported blanks and preserve existing
answers. Do not reject a whole upload solely because some answers already exist
or ask the employee to erase them.

Preparation notes live in the right-hand document guide (and in the question-list
fallback). An incomplete run shows exactly one warning (with the count of
unassessed locations); unresolved and AI-excluded locations stay open lists
below it. Everything else sits behind **Details**. Other notes group
document reading, response locations, answer proposals, conditions and writing
limits in plain language; details are collapsed by default. Counts are diagnostic
notes, not missed-question totals or accuracy. Limit the guide header height so
long notes cannot push the question/source list out of reach.

### Review (v1.2: in the document only)

The review happens in the questionnaire itself, opened in the local ONLYOFFICE
editor (Word and Excel). There is no question list and no right-hand panel; the
sidebar folds to icons so the document gets the width.

- **One bar above the document**: file name with products and responding company,
  the colour legend with real counts ("6 suggested", "2 need your answer"),
  **How to review** (a short popover), **Preparation details** (a drawer with
  the preparation notes; it becomes an amber "Not everything was read" when
  preparation was incomplete), a quiet save status and the one primary action
  **Continue to approval**.
- **Colours**: green = an initial suggestion from Knowledge, red = a detected
  question that needs the employee's answer. Colours never mean certain or
  correct and do not update while typing.
- **Comments are the explanations, kept short.** A suggestion's "Limbua AI"
  comment names its source (title, location, validity, how many more) and at most
  one "Check:" line; an open question's says "Needs your answer", one "Why:" line
  (the first sentence of the most specific reason) and any withheld Knowledge
  value. Every comment ends with a `Ref: Q12 · reason_code …` line so the
  developer can trace it.
  A comment for an empty answer area sits on the question beside it, so it is
  visible. Existing answers and not-applicable questions get none. The browser
  writes the wording (both languages) when the draft is first opened; the server
  only places it, in the temporary draft. Export removes our comments, replies
  to them and any comment part left empty (Word comments and Excel notes,
  including Excel's threaded form), and keeps comments the employee wrote.
- The employee edits directly in Word/Excel, also blanks the system missed.
  **Continue to approval** saves and waits for that exact revision; approval
  exports exactly that saved file without rematching.
- **Editor not running**: the screen says so, shows the two start commands and
  a Retry; the prepared review stays open. There is no fallback list.
- Keep a clear distinction between an AI suggestion, an employee document edit
  and content already present when uploaded. Employee edits are document-only:
  they never change Knowledge directly or inherit a suggestion's evidence
  (learning reads them after export, see LEARNING.md). Pre-existing answers,
  signatures, stamps and bank data stay protected or manual. Stale
  input/context/Knowledge requires a new preparation.

### Attachments and export

Requests stay separate from Yes/No answer decisions. Show the requested document,
question/context, linked condition where known, selected files or current status.

- Where the form asks for a file (sheet, cell, paragraph, question number) is
  not shown as text; an ⓘ beside the request shows it on hover or focus.
- Actions are **Add existing file**, **Upload file**, **Skip**, and valid
  conditional not-applicable. Saved certificates and product flowcharts open a
  compact selector with documents related to the request first, other saved files separately,
  holder/site titles, expiry, coverage notes and an Open PDF link. No default
  selection or automatic attachment. Expired/future/superseded/restricted/altered
  library files are unavailable; a replacement can be uploaded.
  Flowchart requests prioritize explicit product labels, otherwise the selected
  product and its parent family. This only ranks files for manual choice.
  One request can include several files. Each selection has Remove; removal
  affects only this review. A same-name upload replaces that selected version,
  while other uploads are added. Removing the final file makes the request open.
  Use Skip, not “Leave unresolved,” in the UI; skipped still means no file supplied.
- A bottom **Skip remaining** handles only missing tasks, without touching supplied
  files or prior decisions. Untouched tasks block export.
- A linked “if yes” request can be not applicable only for a reviewed No.
- Align the PDF/DOCX/XLSX/PNG/JPEG and 20 MB help text beneath the checklist.
  The heading, instructions, request text, actions and footer share one left edge.
  Status badges stay in a separate right-hand column; actions wrap on small screens.
  Separate download buttons with clear horizontal/vertical space.
- Offer reviewed DOCX/XLSX, reviewed data/report and optional attachment ZIP as
  distinct actions. The combined questionnaire/supporting-file ZIP is the primary
  download when attachment tasks exist. Put the questionnaire and chosen files
  together at the ZIP's top level with no nested folder or text checklist.
  Keep original filenames when possible; number colliding names without losing
  files. Supporting-file status and skipped requests remain on screen.
  Do not imply embedded attachments, verified certificates,
  created signatures or a legally certified result.
- Show accepted, edited, skipped, manual, preserved and not-applicable outcomes
  accurately. “100% resolved” is misleading if manual work or skipped files remain.
- Once required decisions are made, one click on **Create reviewed file** exports.
  A stale backend shows an actionable restart message before preparation/export.

## Knowledge screens

### Structure (v1.2)

Knowledge follows how people ask: *where is something?*, *what needs a person?*
and *what changes next?* One page scrolls; nothing scrolls inside a box except a
menu and the To review list. The sidebar entries are the Knowledge sections.

- **Overview**: the heading, one large search over companies, sites, products,
  documents and answers (results grouped into places and answers; a result opens
  its page), a **Certificates to renew and values to decide** card with the To review count, the
  reasons as clickable counts (Expired, Expires soon, …) and **Show them**; six
  area tiles with counts and "to review" numbers (every such number counts items
  on the To review list, nothing else); Expiring next and Recent changes. When
  nothing waits, one calm line says so.
- **Lists** are plain tables with a search once they hold more than a few rows:
  companies, sites and products (product variants under their family) with fact
  and to-review counts; people with responsibilities, email and phone; documents
  with type, validity, the number of facts they support, type and "expired or
  due" filters. The heading offers only the matching **+ Add** action.
- **Profile** of a company, site or product: a breadcrumb, the name, type and
  description, **+ Add fact**, a key-details panel (address, phone, email,
  website; operator, maker, factory and family as links), contact people as
  name badges, then search-in-page and *All facts / Only to review*. A section
  index stays in view beside the section cards (an amber dot marks a section with
  something to review). Sections come from the topic's stored section in a fixed
  order: Company & contacts, Certificates & registrations, Quality & food safety,
  Hygiene & foreign bodies, Allergens & diet, Product specification, Sites &
  logistics, People & environment; topic subheadings appear when a section holds
  several. "Also applies here" is the last section.
- **Fact rows**: label (with "Only for …" scope), answer (up to three lines), a
  chip only for problems and an arrow. A row opens in place: checked / next
  review / valid dates, responsible team, sources with location and file link,
  example question wording, notes, Edit and Delete. A protected value reads
  "Protected value (not shown)" with a lock, never as a warning on the whole entry.
- **Editing** opens in a side drawer over the page (Escape or the backdrop
  closes it), so the page being edited stays in view. Every change (fact,
  certificate, company, product, document, employee, deletion, History
  restoration) has the same two steps: **Edit** (sections such as What it says,
  Where it applies, Supporting sources, Validity and review, Why this change)
  and **Check and save** (the exact change as before/after cards, final ticks,
  **Save permanently** or the red delete button). The buttons stay at the bottom
  of the drawer. Scope uses a tick-list picker whose empty state reads
  "Everywhere (no restriction)"; owners, document types, authorities and value
  types show words, never IDs. Questionnaire wording is optional and folded.
- **Person page**: name badge, organisations, Edit/Delete, the current position,
  telephone and email, each with the document it comes from (several current
  values stay visible and are pointed out), then the responsibilities as rows
  with Current/Planned/Previous that open to their dated assignments.
- **History**: one page in the sidebar, searchable, grouped by Today, Yesterday
  or date. An entry opens in a drawer with its before/after; **Restore** (when
  restorable) and **Delete History entry** happen in that drawer, each with its
  own confirmation.
- **To review** holds what a date made out of date: certificates (expired,
  expiring within 30 days, update date passed) and certificate documents that no
  certificate record covers. An expired certificate leaves the list once a newer
  current one of the same standard and holder exists; a replaced document is
  history. It also holds values **On hold** (reason "Unclear": the sources
  disagree), each with a **What is unclear** box showing the record's notes in
  plain words: which sources say what, and what to decide. A certificate's own
  status fact is decided with the certificate and is not listed twice. Ordinary
  facts never appear because of a date: they stay valid until someone changes
  them (in Knowledge, or later through learning from a reviewed questionnaire),
  and there is no yearly "still correct" check. The queue: the list on the left (filterable by reason), the item in focus
  on the right ("1 of 4", the reason in plain words with its date, its sources);
  certificates offer **Enter new certificate** and **No longer valid**, documents
  **Edit document details** and **Open document**. Each action saves through the
  validated maintenance route with History. Skip moves on.
  Two tabs sit above the queue: **Knowledge checks** (the above) and **From
  questionnaires**: what exported questionnaires suggest learning
  (the private project notes). The sidebar count is both together. A suggestion
  shows its questionnaire and date, Suggested → You wrote, what saving does and
  the model's reason, and "Changed the same way in N questionnaires" when it
  repeats. **Save for all forms** opens *Check before saving* (the answer, a new
  kind of question, what it replaces) and saves after **Confirm and save**;
  **Change** lets the employee correct the answer, which Python checks before the
  same confirmation; **Only this questionnaire** saves nothing ("Don't save" for a
  card from a note). Deciding needs no open review. Above the list, **Tell
  Knowledge something** takes a note in the employee's own words; its lasting
  facts become cards below, nothing is saved before confirmation. The Learn panel
  after export also has a general note ("Anything else Knowledge should know?")
  besides Explain on each answer.
- **Certificates** (contract 2.0): a table grouped by standard (holder, what it
  covers, validity with days left, Certified / Not certified and problem chips),
  *current only* by default, + Add certificate. A certificate page shows holder,
  coverage, issuer, number, dates, documents with page and file, Edit and Delete.
  A status row on a profile says it comes from a certificate and opens it; To
  review lists the certificate record once, with the same three actions.
- New facts and certificates show their **automatic identifier** (read-only) in
  the form; nobody types an ID for them.
- **Document page**: type, issuer, issue and validity dates, notes, Open file,
  Edit details, and every fact that relies on the document, with its subject.
- **Person** and **Advanced** records reuse the detail component in page flow.

Counts come from the snapshot and are never hard-coded.

### Employee profile

Show one corroborated person, with a clear name, organization, recorded position,
telephone, email and function chips. A person must not appear once per
role or per name/email/phone fact. Removing salutations or consolidating equivalent
phone formatting changes only display, never approved document values.

Functions such as Accounting, Sales, Purchasing, Quality and Emergency belong
inside the profile. A 24-hour emergency function holds its phone/email/position
together. Expand functions to see dated and source-specific assignments. The
current bundle is used automatically and supplies the main contact details and
employee-editor defaults. Use the snapshot's check date, not the browser clock,
to distinguish **Current contact**, **Previous contact** and **Planned contact**.
Older and future values remain inspectable inside their functions, rather than
appearing as simultaneous current numbers. Warn about disagreements between
current assignments. Never infer skills/formal job titles from responsibilities.
Personal name/email/telephone/position facts use employee labels in both languages.
Their question mappings remain separately inspectable; a reusable contact fact
does not itself mean that a questionnaire signer has been selected.

A name match alone is insufficient for grouping. Keep unknown or ambiguous
identity records in Needs classification. A management contact named only in an
older reference is added with its source, never guessed. Unnamed management
contacts stay unassigned with a reason;
never invent an employee named `contact · management`.

### Other Knowledge details

Use compact, labelled information tables grouped by company, product, certificate
or operational topic. Clicking a value opens its scope, approval, dates, notes and
evidence. Certificate catalog presence alone grants no certification status.
When linked question meanings have descriptions, show those explanations beside
the stored value, with links to the meaning records. Keep them read-only here;
they explain usage and cannot change a value, scope or approval.

Company-category facts about a site use that site's catalog name, rather than
the generic Company topic label. Equivalent phone/fax formatting is grouped for
display only within the same predicate, subject and scope; `(0)` after an
international code is treated as optional notation. Show the approved record
first and retain the individual source/format records in an expandable section.
Explain an older record's retirement separately from whether the number is
current. Never merge distinct numbers, scopes, redacted values or unavailable
text, and never change canonical approval or answer resolution through grouping.

Search and filters must not combine one role's customer scope with another role's
answer. Source opening needs a real permitted local file; otherwise show unavailable.
Restricted values/private details are redacted server-side, including derived
titles/search. Maintenance/date warnings use the displayed current date, not the
questionnaire's processing reference date, and do not claim universal usability.
Ordinary browser processing uses today's date automatically.

Each Knowledge section has its own "+ Add" buttons in its header, offering only
what belongs there; an opened entry shows edit (pencil) and delete (trash) icons
in a toolbar at its top, and delete always goes through the confirmation step.
Restricted/uneditable state must be explicit. Local-team forms support facts, employees, products,
companies (Add company, so a new responding company can be chosen) and sources; certificates are maintained through their sourced status/scope facts.
Old/new previews show values, approval, dates, scope and evidence outside technical
JSON. Employee changes need an explanation and confirmation attributed to the
optional Settings name or Limbua team; generated
contact wording comes only from the responsibility vocabulary. General
intent/profile/rule editing remains outside this UI. Renewed documents are new
sources. History can restore additions, edits and deletions after validation;
permanent History removal has a separate confirmation flow.

## Required states and visual checks

Cover empty/loading/retry; invalid file/date/context; missing/rejected API key;
unavailable server; proposed/manual/preserved/not-applicable rows; multiple sources;
long values; stale review; pending decisions; export success/failure; missing/skipped
attachments; missing local source; restricted facts; alternate employee details;
unassigned contacts; zero search results; and restricted/uneditable Knowledge records.

Use keyboard-accessible controls and clear labels. A proposal whose answer is
No still uses **Accept suggestion**, never an ambiguous generic Yes button.
Compare real supported outputs against their references as well as checking the
browser. English/German component tests pass. The 2026-10-06 Safari check verified
the two setup selectors, Settings without an Admin switch and direct Knowledge
editing controls. Developer acceptance of the complete review/edit workflow remains
part of the next usability check.

Editable Word/Excel questionnaire review is a required product direction with an
optional local prototype. Keep it separate from Knowledge maintenance and History;
document edits never become permanent company facts automatically.
