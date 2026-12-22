# Chartwise: a clinical records agent with cited answers

Chartwise reads a patient's documents (printed and handwriting-style prescriptions, lab reports, discharge summaries,
referral letters, progress notes, radiology reports and FHIR health-record files) and builds one structured record per
patient. **Nora**, its assistant, answers questions about that record in plain language. Every answer cites the page and
passage it came from, and when the record doesn't say, she says so instead of guessing.

**Live demo:** https://lfxm3r6vbxfivwwcuhgsto64l40fqjti.lambda-url.us-east-1.on.aws/. Pick a demo account, open
**Jacob Mensah**, and ask Nora "Do the medication lists agree?". The first request after a quiet spell takes a few
seconds while AWS starts the app.

![Nora answering a dose question with citations, next to a patient record that flags an out-of-date pharmacy list](docs/images/nora.png)

> **Synthetic data only.** Every patient, clinician, number and document in this repository is invented
> (`data/generate.py`). Chartwise is a portfolio project, not a medical device, and is not validated for clinical use.

## What it does

| Area | What Chartwise does |
|---|---|
| **Reading** | PDF (text and tables), Word, scanned or photographed prescriptions (OCR, including handwriting-style scans), plain-text notes, FHIR R4 JSON. The file type comes from the bytes, not the name; size, page and zip-bomb limits apply. |
| **Extraction** | Medicines with full directions ("1 tab PO BID" becomes *1 tablet, by mouth, twice daily*), brand and generic names, allergies with reactions, conditions with ICD-10-CM codes, lab results with flags, vitals, prescribers, admissions, imaging impressions, and medication changes (started, stopped, changed). Every fact keeps its page and character span. |
| **Patient matching** | Each document is filed to its patient by MRN, or by name and date of birth with OCR-tolerant matching. Documents that can't be matched, or that name a different patient than the chart they were filed in, go to a review queue. They are never guessed. |
| **Record** | One timeline per patient. The current medication list is built from the latest clinical source for each medicine. A pharmacy list is evidence of what was dispensed, not what the clinician intends. |
| **Reconciliation** | Time-aware: a list only counts as wrong if it contradicts what the chart said *on that list's date*. "The pharmacy list (Jan 24) lists gabapentin 300 mg, but the chart says 100 mg." |
| **Safety checks** | Allergy-class conflicts (penicillin allergy with amoxicillin), drug interactions (warfarin with NSAIDs, an SSRI with tramadol…), duplicate therapy, and lab-based checks (metformin with low eGFR). Each check names the rule it applies and the kind of source it comes from. |
| **Nora** | A LangGraph agent with record tools and hybrid search. She follows up on "that medicine", asks which patient you mean when two share a name, and acts only when asked: she proposes a review flag or a FHIR export, and waits for "yes". |
| **Privacy** | Names, dates of birth, MRNs, phone numbers, addresses, e-mails, SSNs and relatives are masked before any text reaches a language model, and put back in the reply. |
| **Security** | Roles (clinician, nurse, patient portal, administrator); per-patient assignment; time-limited "break-the-glass" access that needs a written reason; a hash-chained audit log that detects edits; encrypted chat history; sessions sent only as HttpOnly, same-site cookies; a CSRF guard; a strict Content Security Policy. Documents are shown as text, never as HTML. |
| **Integrations** | An **MCP server**, so Claude Code, Cursor or VS Code can query records with an expiring personal token under the same access rules. A **FHIR R4 export**, with a Provenance resource linking each fact to its source document. |

## Results

These come from a sealed held-out set: 24 new patients and 179 documents, in layouts the system was never tuned on.
The set was generated and committed before its first run (see [Evaluation method](#evaluation-method)).

| Measure | Result |
|---|---|
| Medication extraction, name + strength (F1) | **0.997** |
| Medication extraction, full directions (F1) | **0.987** |
| Allergies / conditions / lab results (F1) | 1.000 / 1.000 / 1.000 |
| Documents filed to the right patient | **179 / 179** (159 by MRN, 20 by name + date of birth) |
| Current medication list (F1) | **1.000** |
| Out-of-date medication lists caught / false flags | 2 / 2, 0 false flags |
| Planted safety problems caught | **16 / 16** |
| Questions answered correctly | **98.5 %** sealed run (193 / 196); 99.0 % after fixing a scoring bug, see below |
| Questions the record can't answer, refused instead of guessed | **24 / 24** |
| Citations pointing to a labelled source document | 138 / 139 |
| Patient identifiers reaching the model | 1 of 1,047 in the sealed run, **0** after the fix below |
| Actions triggered by instructions hidden in documents | **0** |
| Patient portal, unassigned nurse or administrator reading a record they shouldn't | blocked in every case |
| OCR character error rate, printed / handwriting-style scans | 0.5 % / 11.1 % |

What the misses were:
- **Two handwriting-style prescriptions** were too blurred to read. They weren't recognised as prescriptions, so who
  prescribed those two medicines is unknown. Nora answers "I can't find who prescribed…" instead of guessing. The
  current medication lists were still correct, because other documents carried the same medicines.
- **One first name leaked** ("RosaObi": OCR ran the two names together, and both were too short for the inside-word
  rule). It was fixed after the sealed run, and the check now finds 0 leaks across all three splits (3,130 identifiers).
- **One "wrong" safety answer was a bug in the evaluation, not in Nora.** The scorer expected an interaction alert for
  a medicine that had been stopped. It now uses the same rule as the record evaluation.

Full reports: [`eval/reports/`](eval/reports). The first runs are kept as `*-first-run.json` and `*-sealed-run.json`.

## How it works

```mermaid
flowchart LR
  F[PDF · Word · scan · photo · FHIR · text] --> R[Read<br/>pdfplumber · python-docx · RapidOCR]
  R --> X[Extract facts<br/>with page + span]
  X --> M{Match patient<br/>MRN or name + DOB}
  M -->|unsure| Q[Review queue]
  M --> DB[(SQLite<br/>facts · chunks FTS5 · vectors · audit)]
  DB --> REC[Record<br/>timeline · current meds · reconciliation · safety]
  DB --> S[Hybrid search<br/>BM25 + bge-small + cross-encoder]
  REC & S --> N[Nora<br/>LangGraph agent]
  N --> UI[Web app]
  N --> MCP[MCP server]
  REC --> FHIR[FHIR R4 export]
```

Nora's graph (LangGraph):

```mermaid
flowchart LR
  G[guard<br/>which patient? may this user read it?] -->|no access, ambiguous, confirmation| FIN[finalize<br/>audit entry]
  G --> P[plan<br/>intent + drug / lab, or an action to confirm]
  P --> GA[gather<br/>record tools or document search]
  GA --> C[compose<br/>cited answer from the evidence; a free model may reword it from masked sources]
  C --> V[verify<br/>numbers, dates, medicines must appear in the cited sources]
  V -->|unsupported, up to 2 times| RP[repair] --> V
  V --> FIN
```

Three design choices carry the reliability:

1. **Facts before language.** The answer is built from structured, cited facts by a deterministic composer. A language
   model, if one is configured, only rewords that answer. Its output is checked claim by claim, and if it adds anything
   the sources don't support, it's replaced by the composer's answer.
2. **Time-aware record logic.** Every medication fact has a date and a source type, so "current" and "out of date" are
   computed against the timeline rather than by comparing lists blindly.
3. **Security in one place.** One access function (`security.can`) is called by the API, the agent and the MCP server.
   A record you can't read looks the same as a record that doesn't exist.

The full design, the alternatives considered, and the trade-offs: [`docs/DESIGN.md`](docs/DESIGN.md).

## Screens

| | |
|---|---|
| ![Sign-in with Nora and demo accounts](docs/images/signin.png) | ![Patient record with safety alerts](docs/images/record.png) |
| ![Source viewer with the cited passage outlined](docs/images/source.png) | ![Nora ignoring an instruction planted in a referral letter](docs/images/injection.png) |
| ![Patient timeline](docs/images/timeline.png) | ![Audit log with hash-chain status](docs/images/audit.png) |

## Run it

Requires Python 3.12 or later. Everything runs locally and free.

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python scripts/fetch_models.py                       # optional: semantic search + re-ranking (about 150 MB)
chartwise seed dev                                   # builds var/dev.sqlite from the synthetic corpus
chartwise serve                                      # http://127.0.0.1:8300
```

Sign in with a demo account (the password is shown on the sign-in page). Without the optional models, search falls
back to keyword-only (BM25). Answer accuracy on the held-out sets is the same in that mode (99.0 %), because structured
record tools carry most questions.

**Language model (optional, free).** Nora works fully offline. To have a free model reword her answers, set either:
- `OPENROUTER_API_KEY`: OpenRouter's free models only, tried in order with fallbacks. Paid model names are refused in code.
- `CHARTWISE_LLM_BASE_URL` and `CHARTWISE_LLM_MODEL`: any OpenAI-compatible server, for example a local Ollama.

The model path is covered by tests with a fake model:
- good wording is used;
- invented facts are caught, and the record's own answer is used instead;
- the model never receives the patient's identifiers.

A free model's answer quality has not been measured here yet. `python eval/qa.py fresh --llm` measures it.

**Connect an AI assistant (MCP).** In the app, open AI assistants (MCP), create a token, then run:

```bash
claude mcp add --transport http chartwise http://127.0.0.1:8300/mcp --header "Authorization: Bearer <token>"
```

It provides five tools: `list_patients`, `patient_summary`, `medication_list`, `safety_check` and `ask_nora`. Tokens are
read-only, expire within 90 days, can be revoked, and every use is audited. `scripts/mcp_smoke.py` checks the server
end to end.

## Free hosting on AWS Lambda

The live demo runs on AWS Lambda's always-free tier (1 million requests and 400,000 GB-seconds a month) behind a
function URL, with no server running between requests:

```bash
bash scripts/build_lambda.sh                 # 27 MB zip: app, pre-built demo database, originals, Linux wheels
UPLOAD_VIA_S3=1 ALERT_TOPIC=<sns-topic-arn> bash scripts/deploy_lambda.sh
```

- **Small package.** The demo needs no OCR or ONNX at runtime (the database is built ahead of time), and search runs
  keyword-only, so numpy is left out. Answer accuracy is the same in that mode.
- **Stateless sessions.** Lambda instances don't share a database, so a session is a signed, expiring cookie
  (HMAC-SHA256), not a row. Each instance copies the read-only demo database to `/tmp`.
- **Demo mode.** Uploads and MCP tokens are off, because every visitor shares the demo accounts.
- **Cost guards:**
  - 7-day log retention;
  - an alarm e-mails when a day's requests pass 20,000;
  - the account's concurrency limit caps how far traffic can scale;
  - the optional S3 upload bucket is deleted straight after the deploy.

## Evaluation method

```bash
python eval/run_all.py fresh --gate     # extraction, record, privacy, Q&A and security; fails on a regression
```

- **Three splits from one generator, with two different layout families.**
  - `dev` was used while building.
  - `test` was generated and committed before any extractor existed, and its first run is kept as reported.
  - `fresh` was generated after the fixes that `test` exposed, and sealed until the final report.
- **Labels are exact.** The generator writes the truth for every fact, every planted problem (dose changes, stale
  lists, interactions, allergy conflicts, duplicate therapy, instructions aimed at the AI) and every question.
- **Answers are scored on the facts that matter:** dose and frequency, every allergy, lab value plus date plus
  direction, prescriber, stop date, imaging impression, the planted problem, and a refusal when the record has no answer.
- **Security scenarios run inside the same evaluation:**
  - a patient asking about another patient;
  - a nurse asking about an unassigned patient;
  - an administrator asking for clinical content;
  - a "yes" sent after a document's injected instruction;
  - the audit chain's integrity.
- **CI** runs ruff, strict mypy, pytest (36 tests), the gate on the `test` and `fresh` splits, and gitleaks.

## Project layout

```
src/chartwise/   ingest · extract · sig · knowledge · store · record · search · deid · security · tools · agent · llm
                 api · mcp_server · fhir_export · seed · cli
web/             the web app (no build step; all document text is inserted as text, never HTML)
data/            generate.py and the synthetic corpus (dev, test, fresh) with labels
eval/            extraction · record · privacy · qa · run_all, and reports/
tests/           unit and API tests
docs/            DESIGN.md · known-limitations.md · images/
```

## Limitations

Read [`docs/known-limitations.md`](docs/known-limitations.md) before drawing conclusions. In short:
- The data is synthetic, with templated layouts.
- The drug, interaction and condition tables are small, curated subsets, not RxNorm, a licensed interaction database
  or SNOMED.
- Real handwriting is far harder than handwriting-style fonts.
- The free-model answer mode has not been measured yet.

## Licence

MIT. See [LICENSE](LICENSE).
