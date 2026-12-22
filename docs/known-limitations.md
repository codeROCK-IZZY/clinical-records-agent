# Known limitations

Read these before drawing conclusions from the numbers in the README.

## The data

- **Synthetic and templated.** Every document comes from `data/generate.py`. The `test` and `fresh` splits use a
  different layout family from `dev`: different headers, abbreviations, brand names, table column order, and
  JPEG-compressed photos. Even so, they share the generator's vocabulary and structure. Real records are messier:
  free-text narrative, copy-forward errors, faxes, multi-page tables, and outside formats such as C-CDA.
- **Handwriting is simulated** with handwriting-style fonts, blur, rotation and noise. Real handwriting is far harder:
  expect much worse OCR than the 11 % character error rate measured here.
- **Small numbers.** Each held-out split has 24 patients and about 180 documents. A one-document difference moves a
  percentage by about half a point.

## Clinical content

- **The drug list (40 medicines), interaction rules (11) and condition table (20) are curated demo subsets.** Missing
  drugs are invisible to extraction, and missing interactions aren't checked. Nora's safety answers say this.
- **No RxNorm, LOINC or SNOMED codes.** Conditions carry ICD-10-CM codes, but medicines and labs are exported to FHIR
  with text codes only.
- **The safety checks are rules, not clinical decision support.** They have not been through clinical safety review
  and must not be used for patient care.
- **Dose changes are taken at face value.** A typo in a source document becomes the current dose. Reconciliation
  surfaces disagreements between documents, but can't know which one is right.

## What the evaluation found and what was changed afterwards

- **First `test` run** (`eval/reports/*-test-first-run.json`), with three problems:
  - "cap" (capsule) on medication lines was read as CAP (pneumonia), giving 22 false conditions;
  - prescriber names that OCR had joined together weren't parsed;
  - doses read with the letter O instead of zero weren't recognised.

  These were fixed afterwards. The fixes were tuned against the `test` split, so `test` no longer counts as unseen,
  which is why the sealed `fresh` split exists.
- **Sealed `fresh` run** (`eval/reports/*-sealed-run.json`), with three findings:
  1. Two handwriting-style prescriptions were too blurred to recognise. Their medicines and prescribers were missed.
     **Not fixed:** they are flagged for human review, as designed.
  2. One identifier leaked: OCR ran "Rosa" and "Obi" together, and both parts were too short for the inside-word rule.
     **Fixed afterwards:** the joined first-and-last form is now masked at any length, and 0 leaks remain across
     3,130 identifiers in all splits.
  3. One safety question was scored wrong because the evaluation's rule differed from the record evaluation's: it
     expected an alert for a medicine that had been stopped. **Fixed in the scorer**, which moved answer accuracy from
     98.5 % to 99.0 %. The sealed report is kept unchanged.

## The language-model mode

- **Not measured on the held-out sets.** No free model was configured on the build machine. The path is tested with a
  fake model (good wording used, invented facts rejected, no identifiers sent). `python eval/qa.py fresh --llm`
  measures it once `OPENROUTER_API_KEY` or a local OpenAI-compatible server is set.
- **The claim checker has limits.** It checks numbers, dates, medicine names and citation numbers. It does not check
  meaning: a model could, in principle, reverse a sentence's sense ("was stopped" → "was started") while keeping the
  same facts. The composer's wording is kept on any doubt, but that kind of check would need an entailment model.

## The live demo

- **Lighter than the local app.** It runs offline (no language model), with keyword search and uploads off.
- **Per-instance changes.** Each Lambda instance starts from the same demo database, so flags, emergency-access grants,
  chats and audit entries made in the demo last only as long as that instance (minutes to hours), then reset.

## Engineering

- **Single-node design.** SQLite with per-thread connections, and in-memory rate limits that reset on restart. Fine
  for a demo, not for several workers. See DESIGN.md §7.
- **Single-patient scope.** Embeddings are computed lazily per patient on the first search, so first-question latency
  can reach about 4 s (the p95 in the reports). Questions across patients ("which of my patients…") are deliberately
  out of scope.
- **Upload limits.** Uploaded originals are stored unencrypted in `var/files/` on the demo server. Production would use
  encrypted object storage.
