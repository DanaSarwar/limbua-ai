# Evaluation

This folder measures how well Limbua AI fills questionnaires. It is
evaluation data and tooling only. **The application never reads it**, so it
can never become a hidden answer source; a test enforces this. All company
answers still come from `data/knowledge.json`.

## The scorecard

The scorecard compares a filled questionnaire with an **answer key** and grades
every answer slot.

| Outcome | Meaning |
| --- | --- |
| correct | The expected answer is there (extra words are fine; a typo in a plain word is fine, never in an e-mail address, ID or number) |
| partial | Only part of it is there, for example the name without the VAT number |
| **wrong** | A different answer, or text in a manual-only field (signature, bank data). **Must be 0** |
| moved | The right answer in another cell of the same row: check the placement |
| missed | The key has an answer, but the file is blank there |
| extra | The reference left this blank but the file has text: review it (it may be a correct bonus answer or a misplaced one) |

**Precision** = correct ÷ (correct + partial + wrong): how trustworthy the
suggestions are. **Coverage** = correct ÷ everything answerable: how much work
the engine saves.

### Commands

Run these from the project folder with the project's Python:

```bash
python -m evaluation.scorecard list
python -m evaluation.scorecard run FORM
python -m evaluation.scorecard score FORM path/to/filled.docx
python -m evaluation.scorecard summary
```

- `list` shows the forms that have a key.
- `run` fills the blank form with the live model (the browser's normal setup:
  the responding company of Knowledge's default setup, today's date, and the
  product and signer the key names unless `--product` or `--signer` names
  another), then scores the result.
- `score` grades a file you already have, for example one downloaded from the
  browser after accepting all suggestions.
- `summary` shows the latest result of every form, including the engine commit,
  so engine versions can be compared.

Results and the generated files are saved in `output/scorecards/` of the
company's data root (`LIMBUA_DATA_ROOT`, by default the project folder), so
`summary` shows only the chosen company. The folders are Git-ignored, because the results contain
company values.

### Why answers were missed

`run` also saves an **engine trace** next to the filled file
(`<form>-<time>.trace.json`). It records the engine's own decision for every
position: whether a question was mapped there, what the model selected, which
checks refused it and whether it was written. Scoring then labels every missed
slot with a cause, and `summary` adds a table of causes per form, so the
biggest cause can be fixed first:

| Cause | Meaning | Usually fixed in |
| --- | --- | --- |
| not_detected / dismissed_as_layout | No question was mapped to this place | Engine (prompt, document view) |
| question_rejected | A question was found, but the mapping failed a local check | Engine or that check |
| no_knowledge_chosen | Question found, Knowledge has a matching value, model chose nothing | Engine (prompt, Knowledge view) |
| knowledge_gap | Question found, no current Knowledge value resembles the answer | Knowledge |
| knowledge_not_eligible | The chosen fact is expired, restricted or out of scope | Knowledge |
| held_for_review | An answer was found but waits for the reviewer; the detail says whether it would have been right | Check whether holding was needed |
| verifier_rejected / check_rejected | The verifier or a Python safety check refused the answer | That check, if it was too strict |
| condition_unknown, marked_not_applicable, unsupported_control, write_failed, written_elsewhere | See `miss_causes.py` | Varies |

`knowledge_gap` is a hint, not proof: it compares the expected text with every
current Knowledge value. Files scored with `score` (for example browser
exports) have no trace, so their cause is `unknown`.

## Learning check

```bash
python -m evaluation.learning_check FORM --rerun --transfer OTHER_FORM ANOTHER_FORM
```

Fills the blank form live, lets the key's reference answers play the employee's
edits, reads them the way the app does after an export (cell labels, colleague
switches found by Python, the rest by the live model; the private project notes),
and saves every suggestion one by one, as an employee in To review would, into a
**copy** of Knowledge under `output/learning_checks/` (never `data/knowledge.json`).
The reading is kept in that folder (`learning/reference.json`), so new rules can be
checked again offline with `learning.store.plan_from`. `--rerun` fills the same
form again with the copy; `--transfer` fills other forms with and without it.
Gate: no wrong answer caused by a learned fact. Its drafts are scored without an
engine trace, so contacts newer than an older key count as wrong there.

## Answer keys

Keys are in `keys/<form>.json`. Each slot of the blank form is in one list:

| List | Content |
| --- | --- |
| `answers` | `slot`, `question`, `expect` (the reference text), `type` (`text`; `completion_date` where any date is right; `signer_and_date` where an accepted signer name plus any date is right), `facts` (Knowledge facts with the same value), optional `accept` (other acceptable texts) |
| `choices` | One entry per row of checkboxes: `options` and `expect`, the boxes that should be ticked (`null` = not reviewed); optional `accept`, other complete selections that also count as correct, only where the company's own reference contradicts itself (reason in the key's notes) |
| `manual` | Slots that must stay blank: signatures, stamps, bank data |
| `blank` | Slots the reference left empty |
| `todo` | Slots nobody has reviewed yet (forms with only a PDF reference) |

The demo company's keys (status `generated`) are written
by `python -m scripts.demo_company.forms` from forms whose filled version comes
from the demo Knowledge, so they need no manual review.

A correct answer can match the reference text, an `accept` text or the
**current** value of a linked fact. When Knowledge is updated later (for
example a new sales contact), the key keeps working.

**Newer Knowledge counts as correct.** A reference can be older than the company's
current Knowledge. When the engine's answer comes from a current fact (the run
trace names it) and the reference's text is the value of another fact with the
same meaning (the same responsibility and detail, for example "emergency
contact name", or the same predicate and subject) whose evidence is not newer,
the slot counts as correct: an employee would write the current value
today. A different responsibility stays wrong. Files scored without a trace use
only the rules above (`evaluation/newer_knowledge.py`).

### Building and reviewing a key

```bash
python -m evaluation.scorecard build-key NAME --blank examples/X_Empty.docx --reference examples/X_Filled.docx
python -m evaluation.scorecard build-key NAME --blank examples/X_Empty.docx   # PDF reference: every slot is todo
```

The builder compares the blank form with the filled reference slot by slot. For
Excel it reads the sheet that the blank form opens on, even if the reference was
saved with another sheet open. It prints the answers that match no current
Knowledge value. Each of those is either a Knowledge gap, an outdated reference
value, or extraction noise.

Then the developer reviews the draft and sets `"status": "reviewed"`. A
reviewed key is never overwritten without `--force`. Review rules (agreed
2026-11-19):

- **When references disagree, the most recently filled one wins.** For an outdated
  value, link the current fact in `facts` or put the newer text in `expect`.
- Placeholder text in a reference (for example `XXX`) is not an answer. Move the
  slot to `blank`, or write the real expected answer.
- A slot the engine *should* answer but the reference left blank can be moved
  from `blank` to `answers`.
- Keep two or three forms `held_out`. Never tune the engine on them; score them
  only to check that it generalises to unseen layouts.

### Keys from PDF references

When the filled reference exists only as a PDF, build a todo key, read the PDF,
and write the answers into a small JSON file:

```bash
python -m evaluation.scorecard build-key NAME --blank examples/X_Empty.docx
python -m evaluation.scorecard show-todo NAME
python -m evaluation.scorecard fill-key NAME answers.json
```

`answers.json` has `answers` (slot → text, or `{"expect", "type", "accept"}`),
`choices` (row → ticked option captions or slot IDs), `manual` (slots) and
`keep_todo` (rows or slots that cannot be read from the PDF, for example drawn
tick marks; they stay unscored). Unmentioned slots become `blank`.

### Current keys

Each company lists its keys, with their reference, size and notes, in
`evaluation/keys/README.md` of its data root. A key may set `product` (a product ID or
`none`), `signer` (an employee ID or `none`), `more_products` (further product
IDs, for one form about several products) and `respondent` (an entity ID);
`run` uses them.

## Structural baselines

The older `*_baseline*.json` files record the expected native *structure* of
some forms (field counts, coordinates, applicability rules) without answer
values. The `tests/test_*_evaluation_baseline.py` regressions use them. Keep
them until the rule-based extractors they test are retired.

Knowledge contract 2.0 renamed fact IDs. Keys use the new IDs. A trace saved
before the migration still names the old ones; the scorecard translates them
through `data/migrations/contract-*-fact-ids.json`, so older saved runs score
exactly as before.
