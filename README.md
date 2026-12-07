# Limbua AI

Limbua AI fills in supplier questionnaires (Word and Excel) from a company's
approved knowledge. A language model reads the form and proposes answers; Python
checks every proposed value; an employee reviews every suggestion in the
document and approves the export. Nothing reaches a customer file without that
approval.

The guiding rule: **prefer a missed answer to a wrong one.** Questions that the
approved knowledge cannot answer stay blank and are listed for manual review:
expired certificates, details nobody declared, signatures and bank data.

![A food safety questionnaire in review: green cells are suggestions from Knowledge](docs/images/review-word.jpg)

**See it working:** [DEMO.md](DEMO.md) walks through a full run with the
fictional coffee importer Wolkenbohne GmbH, which ships with this repository.

## How it works

1. **Upload** a blank DOCX or XLSX form and choose the product and the
   responding company. The input file is never changed.
2. **Prepare.** The model reads the whole form together with the company's
   Knowledge, finds the questions and answer areas, and proposes answers as
   Knowledge IDs, not as text of its own. Further passes inspect the draft and
   verify each answer's meaning and placement.
3. **Review** in the document itself, in a local ONLYOFFICE editor. Green marks
   a suggestion, red a question that needs a person; each carries a comment with
   its source or the reason it stayed empty.
4. **Approve and export.** One explicit approval creates a new file from exactly
   the saved document, without the review colours and comments.

## Safety design

| The model may | Python always checks |
| --- | --- |
| read the questionnaire and the full Knowledge | that a proposed answer comes from approved, current, in-scope Knowledge |
| find questions, answer areas, option groups and conditions | that its evidence is issued, unexpired, not superseded and not restricted |
| propose Knowledge IDs for answers | that entity, site, product, signer and date scope match the question |
| | that the answer fits the native layout (cell, checkbox, content control) and reads back correctly |

Model confidence alone never approves a value. A missing certificate never
becomes "No", and a blank reference never means "No". Signatures, stamps and
bank details always stay manual.

## Quick start

You need Python (3.14 is tested), Node.js with npm, and access to a language
model (see below). Run these commands from the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-web.txt
(cd frontend && npm ci && npm run build)
cp .env.example .env        # then enter your model endpoint
python run_web.py
```

The app opens at <http://127.0.0.1:8000> with the demo company. Without a model
it still opens (press Enter when asked for a key): Knowledge and History work,
filling does not.

- **Bring your own model.** The repository contains no API key, no model
  server and no built-in provider. Limbua AI speaks the OpenAI-compatible
  chat-completions API with JSON-schema replies, which many hosted and
  self-hosted services offer (for example vLLM); `.env.example` explains each
  setting. Your key is read from the environment or asked for at start, and
  never saved. Everything you prepare is sent to that endpoint, so use one your
  company has approved for its data.
- **Another provider's API.** If your AI provider does not offer an
  OpenAI-compatible endpoint, an adapter for that provider's own API has to be
  written first: structured (JSON-schema) replies, streaming, error handling and
  token counting, in `questionnaire/model_client.py` and
  `questionnaire/model_request.py` ([Model capacity](docs/MODEL_CAPACITY.md)
  lists what depends on the model).
- **Document review** needs ONLYOFFICE Docs Community running locally in
  Docker: `python -m scripts.start_onlyoffice` (add `--stop` to stop it).
- **Page pictures.** LibreOffice and Poppler let the model see the page layout.
  Without them, processing continues without pictures and shows a warning.

The app is built for one person on their own computer. Do not expose it beyond
localhost ([SECURITY.md](SECURITY.md)).

## Your own company

All answers come from one Knowledge file, `data/knowledge.json`: companies,
sites, products, people and their responsibilities, certificates, typed facts
and their source documents. To use your own company, keep its folder outside
this repository and point `LIMBUA_DATA_ROOT` in `.env` at it; the folder needs
the same layout as the demo (`data/`, `examples/`, `evaluation/keys/`). Never
commit real company data, questionnaires or model transcripts.

## Supported documents

- **DOCX:** body tables and paragraphs, bilingual labels, contact grids, native,
  legacy and static checkboxes, Yes/No/N/A groups, content controls, inline
  blanks and signer blocks.
- **XLSX:** the active worksheet: question/answer tables, label and answer rows,
  drop-down and TRUE/FALSE cells, merged answer areas and signer lines.
- **Not yet:** PDF questionnaires, legacy XLS, Word text boxes, headers,
  footers and nested tables, multi-sheet Excel.

## Project layout

| Folder | Holds |
| --- | --- |
| `questionnaire/` | The application service shared by the browser and the CLI |
| `ingestion/` | Native DOCX and XLSX readers |
| `filling/` | Writers and read-back checks |
| `knowledge/` | Knowledge loading, scope resolution and maintenance |
| `models/` | Typed contracts, including the Knowledge schema |
| `web/`, `frontend/` | FastAPI server and React interface |
| `evaluation/` | Scorecard and answer keys |
| `scripts/demo_company/` | Builds the demo company, its documents and questionnaires |

More: [Architecture](docs/ARCHITECTURE.md), [UI design](docs/UI_DESIGN.md),
[Model capacity](docs/MODEL_CAPACITY.md), [Evaluation](evaluation/README.md).

## Development

```bash
pip install -r requirements-web.txt -r requirements-dev.txt
python -m unittest discover
(cd frontend && npm test && npm run build)
```

## Licence

Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE). Limbua AI was
built for LIMBUA; all company data in this repository is fictional.
