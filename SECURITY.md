# Security

## Reporting a vulnerability

Please report security problems privately through GitHub: open the repository's
**Security** tab and choose **Report a vulnerability**. Do not open a public
issue for a vulnerability. Expect a first answer within two weeks. Only the
latest version on the default branch receives fixes.

## Never share real company data

Issues, pull requests, discussions and attachments are public. Never put any of
these into them:

- a company's Knowledge file, source documents or certificates
- customer questionnaires, blank or filled
- model transcripts, engine traces or scorecard results of a real company
- API keys, model server addresses or `.env` files

To show a problem, reproduce it with the fictional demo company that ships with
the repository, or describe the layout in your own words.

## How Limbua AI is meant to run

- **One person, one computer.** The app listens on `127.0.0.1` only and has no
  login. Do not expose it to a network or the internet.
- **Your own model endpoint.** The repository contains no API key and no default
  model server. You configure your endpoint in `.env`; the key itself is read
  from the environment or asked for at start. It is never saved to a file or
  put into a model message. Everything you prepare (the questionnaire and the company
  Knowledge) is sent to the endpoint you choose, so choose one whose data
  handling your company has approved.
- **Uploaded forms are untrusted input.** Files come from customers. The app
  reads DOCX and XLSX files as data (no macros run) and limits uploads to 50 MB.
- **Exports need a person.** Nothing is written to a customer file without an
  explicit approval in the browser, and the input file is never changed.
- **The optional document editor** (ONLYOFFICE Docs Community) runs locally in
  Docker and is reachable only from this computer.
