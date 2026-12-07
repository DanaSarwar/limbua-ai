# Answer keys of the demo company

The questionnaires in `examples/` and these keys are written by
`python -m scripts.demo_company.forms` (status `generated`; the rows are listed in
`scripts/demo_company/form_specs.py`). Rules and the key format are in
`evaluation/README.md`. Each filled form scores 100% against its key.

| Key | Layout | Language | Answers / checkbox rows | Note |
| --- | --- | --- | ---: | --- |
| `muster_roesterei` | Word table with tick boxes | German/English | 29 / 11 | General questionnaire, no product |
| `beispiel_naturkost` | Word content controls, allergen grid | German | 45 / 4 | Product specification |
| `sample_roasters` | Excel, Yes/No drop-downs | English | 30 / 0 | Supplier approval |
| `example_foods` | Excel, TRUE/FALSE boxes | German | 17 / 7 | **Held out** |
| `specimen_trading` | Word writing lines, "Yes ( ) No ( )" | English | 17 / 5 | **Held out**; respondent the US entity; bank fields stay blank |
| `fiktiv_feinkost` | Word table with tick boxes | German/English | 29 / 8 | **Held out**, added after the engine work; an expired certificate and an undeclared test result stay blank |
| `placeholder_provisions` | Excel, Yes/No drop-downs | English | 27 / 0 | **Held out**, added after the engine work; annual turnover and two missing certificates stay blank |

Every form contains trap questions that Knowledge cannot answer. Signatures,
stamps and bank details are `manual` and must stay blank.
