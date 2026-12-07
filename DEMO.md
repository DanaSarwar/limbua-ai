# Demo: Wolkenbohne GmbH

This repository ships with a complete fictional company so that Limbua AI can be
tried and measured without real data. **Wolkenbohne GmbH** is an invented
green-coffee importer that buys from South American partner farms. Every person,
address, certificate, certifier and customer is made up; phone numbers are
reserved or impossible, e-mail addresses end in `.example`, and the source
documents are marked as fictional.

The pictures below come from a live run on two demo questionnaires that the
engine had never seen.

## The company

`data/knowledge.json` holds the demo Knowledge: a German importer with a US
office and its Colombian, Peruvian and Brazilian partners, sites, coffees, people with several
responsibilities, certificates and typed facts, each backed by a source document
in `data/evidence/`. Some gaps are deliberate: an expired organic certificate, a
test result nobody declared, figures the company does not publish. A careful
employee would leave those blank, and so must the engine.

`scripts/demo_company/` builds everything:

```bash
python -m scripts.demo_company.build   # Knowledge, source documents, questionnaires, keys
python -m scripts.demo_company.forms   # only the questionnaires and keys
```

## The questionnaires

`examples/` holds seven questionnaires from invented customers, each as a blank
and a filled version, in the layouts real customers send:

| Questionnaire | Layout | Language |
| --- | --- | --- |
| Muster Rösterei, supplier self-assessment | Word table with tick boxes | German/English |
| Beispiel Naturkost, product specification | Word content controls, allergen grid | German |
| Sample Roasters, supplier approval | Excel, Yes/No drop-downs | English |
| Example Foods, supplier questionnaire | Excel, TRUE/FALSE boxes | German |
| Specimen Trading, vendor questionnaire | Word writing lines, "Yes ( ) No ( )" | English |
| Fiktiv Feinkost, food safety | Word table with tick boxes | German/English |
| Placeholder Provisions, responsible sourcing | Excel, Yes/No drop-downs | English |

The filled version holds what a careful employee would write. Every form also
has trap questions that Knowledge cannot answer, plus signatures and bank
fields that must stay blank. The answer keys are in `evaluation/keys/`.

## A run, step by step

**1. Upload and prepare.** Choose a blank form, the product and the responding
company. The model reads the whole form with the Knowledge in five steps; no
file is written yet.

![The five preparation steps](docs/images/preparing.jpg)

**2. Review in the document.** Green cells are suggestions from Knowledge, red
cells need a person. Here "Annual turnover" is not in Knowledge, so it stays
empty and red instead of being guessed.

![An Excel questionnaire in review](docs/images/review-excel.jpg)

**3. Approve and export.** One approval creates a new file from exactly the
saved document.

![Approve and export](docs/images/approve-export.jpg)

![The reviewed file is created; the Learn panel asks what Knowledge should learn](docs/images/export-done.jpg)

**4. Knowledge that needs attention.** The expired Naturland certificate is
never used for answers. To review lists it so someone can renew or remove it.

![To review: an expired certificate](docs/images/to-review.jpg)

After an export the app offers to learn from the employee's corrections. Every
learned change is only a suggestion in To review; Knowledge never changes by
itself.

## Measured quality

The scorecard runs the full pipeline on a blank form and compares the result
with the answer key. A **wrong** answer is the failure that matters; a
**missed** answer is left to the employee. The last two forms were written
after the engine work and used as unseen tests:

| Form | Layout | Correct | Wrong | Missed |
| --- | --- | --- | --- | --- |
| Fiktiv Feinkost, food safety | Word table, German/English | 34 of 35 | 0 | 1 |
| Placeholder Provisions, responsible sourcing | Excel drop-downs, English | 27 of 27 | 0 | 0 |

Every trap question stayed blank. The one miss, a combined "Place, date" field,
was refused by a safety check rather than risk a wrong signer. Each form took
about a minute.

Run it yourself (this calls your model):

```bash
python -m evaluation.scorecard list
python -m evaluation.scorecard run fiktiv_feinkost
python -m evaluation.scorecard summary
```

Rules and grades: [evaluation/README.md](evaluation/README.md).
