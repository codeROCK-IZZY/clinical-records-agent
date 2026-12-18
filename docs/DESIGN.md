# Chartwise design

## 1. Problem

A clinician meeting a patient gets a stack of documents from several places:
- a discharge summary from the hospital;
- lab reports;
- a scanned prescription;
- a referral letter;
- the pharmacy's medication list.

Doses change between them, lists go out of date, and the one allergy that matters is on page three of a letter.
General-purpose chat assistants answer fluently from such material but can state a dose that no document contains,
which is unacceptable here. The goal is a tool that:
- reads every common format, including scans;
- builds one trustworthy record;
- answers questions **only from that record, with a citation for every fact**;
- flags what a person should review;
- refuses to guess.

## 2. Requirements

| Requirement | How it is met |
|---|---|
| Every stated fact traceable to a page and passage | Facts store `page`, `start`, `end`, `quote`. Answers carry numbered citations, and the UI opens the original text with the passage outlined. |
| No invented facts | The composer builds answers only from cited facts. Model wording is checked claim by claim (numbers, dates, medicine names, citation numbers) and replaced if unsupported. |
| Say "not in the record" | Document questions need a minimum match. With no structured fact and no good passage, the answer is "I can't find…" (24 / 24 refusals on the sealed set). |
| Know what is current | A time-aware medication timeline: latest clinical source per drug, explicit stop events, and pharmacy lists treated as dispensing evidence. |
| Catch dangerous combinations | Rule tables for allergy classes, interactions, duplicate therapy and lab checks, each naming its source. |
| Privacy toward third-party models | `deid.Masker` removes direct identifiers before any model call and restores the name in the reply. |
| Least privilege | Roles, assignments, break-the-glass with a reason, and administrators without clinical access, in one `can()` function used everywhere. |
| Accountability | An append-only, hash-chained audit log, verifiable from the admin screen. |
| Works for free and offline | Local OCR and ONNX models, SQLite, an offline composer. A model is optional and free-only. |

## 3. Pipeline

1. **Ingest** (`ingest.py`):
   - **Type detection:** from the magic bytes, not the file name.
   - **PDF:** text through pdfplumber. Tables become tab-separated rows, so values stay attached to test names. A page
     with no text layer is rendered and sent to OCR.
   - **Images:** RapidOCR (PP-OCR ONNX). Lines are rebuilt in reading order by vertical overlap, and output is
     normalised: accents folded (OCR read "Lísínopríl"), and "O" inside a dose becomes "0" ("2OMG" → "20MG"). Results
     are cached by content hash.
   - **FHIR bundles:** rendered as lines, so search and citations treat them like any document. The structured
     resources are also kept.
   - **Limits:** 25 MB, 200 pages, and 100 MB uncompressed for Word files (zip-bomb guard).
2. **Extract** (`extract.py`, `sig.py`): dictionary and rule-based, so it runs offline and every value has a span.
   - **Classification** by layout cues.
   - **Document date** from type-specific labels.
   - **Header identity:** name, date of birth, MRN. It tolerates OCR joining words and the I/l confusion.
   - **Medicines:** generic and brand aliases. For scans only, a fuzzy match within 1–2 edits. Strength normalisation.
     Directions parsed into dose, route, frequency and as-needed, including Latin abbreviations and OCR text with no
     spaces ("Take1tabletbymoutha+bedtime").
   - **Medication events:** started, stopped and changed, from plan and change sections.
   - **Allergies:** from the allergy section only, so "aspirin" in an allergy line is never a medicine.
   - **Conditions:** short aliases such as "CAP", "AF" and "GAD" count only in problem-list context and never on a
     medication line. "1 cap PO" is a capsule; finding that was the first held-out test run's main lesson.
   - **Labs:** by header-aware table parsing.
   - **Unreadable lines:** an Rx line with no recognisable medicine becomes a `needs_review` fact, never a guess.
3. **Match and store** (`store.py`):
   - **Matching:** MRN exact, else name plus date of birth (SequenceMatcher ≥ 0.85 on letters only). Unmatched
     documents go to `needs_patient`. A document filed under one patient whose header names another becomes
     `identity_conflict`. Both go to the review queue.
   - **Storage:** SQLite (WAL) for patients, documents, pages, facts, chunks with FTS5, vectors, users, assignments,
     break-glass grants, tokens, sessions, chats, reviews and audit.
4. **Record** (`record.py`):
   - **Medication timeline:** facts sorted by document date. On the same date, a list entry outranks a plan line, and a
     stop wins last.
   - **Current status:** comes from the latest clinical source.
   - **Prescriber:** the prescription document if there is one, otherwise the clinician who wrote the note in which the
     medicine first appears.
   - **Reconciliation:** compares each outside list (pharmacy, referral) with the chart's state *on that list's date*.
   - **Safety:** runs on the current list plus unique allergies plus the latest labs.
5. **Search** (`search.py`):
   - **Keyword:** FTS5 BM25.
   - **Meaning:** bge-small-en-v1.5 embeddings, computed lazily per patient.
   - **Fusion and re-ranking:** Reciprocal Rank Fusion, then a MiniLM cross-encoder.
   - **Scope:** every query is limited to one patient's chunks in SQL.
6. **Nora** (`agent.py`): a LangGraph `StateGraph`.
   - **guard:** works out the patient (named in the question, or the chart in focus, which breaks ties between patients
     who share a first name) and checks access.
   - **plan:** a rule-based intent router plus drug and lab entities, with follow-up resolution ("when was it stopped?").
   - **gather:** calls the record tools or search.
   - **compose:** the offline composer, then optional model rewording.
   - **verify / repair** (up to 2 attempts), then **finalize** (audit entry).

## 4. Why these choices

| Decision | Alternatives considered | Why |
|---|---|---|
| Rules and dictionaries for extraction, with a model only for wording | A model for extraction (JSON schema) | Every value needs a span, which an LLM's JSON doesn't give reliably. Free models rate-limit and drift, the evaluation must be reproducible in CI, and the rules reach 0.987–1.0 F1 on unseen layouts. The trade-off is brittleness to truly new layouts (see known limitations). |
| Deterministic intent router | Letting the model choose tools | Routing is testable and costs nothing. The model's freedom is limited to wording, where its errors can be checked. |
| A composer answer first, model second | The model writes from retrieved text | The composer's answer is correct by construction, so the model can only make it more readable. When the model fails or adds claims, the answer degrades to "plainer", never to "wrong". |
| SQLite and FTS5 with vectors in a table | Postgres with pgvector, or a vector database | One file, no server, works on a laptop and in CI. Per-patient scope keeps vector search small (tens of chunks), so brute-force cosine is instant. Postgres is the production path (§7). |
| Masking direct identifiers only | Full HIPAA Safe Harbor | Clinical questions need dates. Masking names, DOB, MRN, contacts and addresses removes who the patient is while keeping what the question needs. This is documented as minimum-necessary disclosure, not de-identification. |
| No-build web app | React with Vite | Runs straight from Python, with no node toolchain for reviewers. Untrusted text is inserted with `textContent`/`append`, never `innerHTML`. The only `innerHTML` is the two static SVGs written in the source. |
| MCP over a token, stateless HTTP | OAuth, or a stdio server | Matches how coding assistants connect today. Tokens are hashed at rest, expire, are revocable and read-only. |

## 5. Security model

- **Authentication:**
  - passwords hashed with scrypt (n=2¹⁴, r=8);
  - the same cost is spent for unknown users, so response time doesn't reveal which usernames exist;
  - a session is a random token stored hashed, sent as an HttpOnly, SameSite=Strict cookie, and expiring after 8 hours;
  - sign-in is rate-limited.
- **CSRF:** every state-changing `/api/*` request must send `X-Chartwise: 1`. A cross-site form can't add a custom
  header, and a cross-site script would need a CORS preflight, which the server never approves.
- **Authorisation:** `security.can(user, action, patient)`. Unknown and forbidden patients return the same 404, and
  Nora answers the same way ("couldn't find anyone by that name in your list"). Administrators have no clinical
  actions.
- **Break the glass:** clinicians only. It needs a reason of at least 15 characters, lasts 4 hours, writes an audit
  entry, and the UI shows a banner.
- **Prompt injection:** an action happens only when the user's own message asks for one and they then confirm it.
  Text addressed to an AI assistant is removed before model calls and reported to the user. The evaluation sends "yes"
  after every planted instruction and counts the actions that follow: there were 0.
- **Audit:** each entry stores the SHA-256 of the previous hash plus the canonical JSON of the entry. `verify_audit`
  finds the first edited entry. The tests tamper with an entry and check that it's caught.
- **Headers:**
  - a strict CSP (`script-src 'self'`, `frame-ancestors 'none'`);
  - `nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`;
  - `Cache-Control: no-store` on the API.
- **At rest:** chat messages and their metadata are encrypted with Fernet. The key comes from `CHARTWISE_SECRET` or a
  generated file.

## 6. Evaluation design

See the README's evaluation section. Three points matter:
1. **The held-out discipline is recorded in git history.** The corpus commit comes before the extractor commit, the
   first `test` run was saved before any fix, and `fresh` was generated after those fixes.
2. **Record-level evaluation is separate from extraction.** A missed prescription still leaves the current list
   correct if other documents carry the medicine, and the two numbers show that.
3. **Safety alerts are checked in two ways.** Planted problems must be caught, and the alerts must also equal what the
   rules produce from the *true* record. The second check isolates extraction errors from rule errors.

## 7. Production path

What would change for real use:
- **Data:**
  - Postgres with row-level security per tenant;
  - S3 for originals, with object lock;
  - KMS-managed keys;
  - a queue for OCR.
- **Clinical vocabularies:**
  - RxNorm for medicines;
  - LOINC for labs;
  - SNOMED CT for problems;
  - a licensed interaction database instead of the demo table;
  - a clinical safety review (e.g. DCB0129 in the UK, FDA CDS guidance in the US) before any alert is shown to
    clinicians.
- **Extraction:** a document-layout model for unseen forms, with the rule engine kept as the span-checking verifier,
  and human-in-the-loop confirmation for low-confidence OCR.
- **Identity:** SSO (OIDC/SAML) with MFA, plus SMART-on-FHIR launch from the EHR.
- **Monitoring:**
  - extraction confidence;
  - refusal rate;
  - claim-check failure rate;
  - a weekly sample of answers reviewed by a clinician.
