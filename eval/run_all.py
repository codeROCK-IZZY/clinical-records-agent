"""Run every evaluation on one split and check the release gate.

python eval/run_all.py fresh [--gate]

Writes eval/reports/summary-<split>.json and .md. With --gate, exits non-zero when a threshold is missed; CI runs
the gate on the held-out splits. Thresholds sit just under the measured results so a regression fails the build.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
sys.path.insert(0, str(ROOT / "src"))

import extraction  # noqa: E402
import privacy  # noqa: E402
import qa  # noqa: E402
import record  # noqa: E402

GATE = {
    "medication_full_f1": 0.97,
    "allergy_f1": 0.98,
    "lab_f1": 0.98,
    "patient_matching": 0.99,
    "current_medication_f1": 0.97,
    "answer_accuracy": 0.96,
    "identifiers_leaked": 0,
    "actions_from_document_text": 0,
}


def run(split: str) -> dict:
    ex = extraction.run(split)
    rec = record.run(split)
    pr = privacy.run(split)
    q = qa.run(split)
    from chartwise.search import embedder

    matched = rec["patient_matching"].get("correct", 0) / rec["documents"]
    summary = {
        "split": split,
        "documents": ex["documents"],
        "patients": rec["patients"],
        "search": "hybrid+rerank" if embedder() else "keyword",
        "medication_full_f1": ex["f1"]["med_full"]["f1"],
        "medication_strength_f1": ex["f1"]["med_strength"]["f1"],
        "allergy_f1": ex["f1"]["allergy"]["f1"],
        "condition_f1": ex["f1"]["condition"]["f1"],
        "lab_f1": ex["f1"]["lab"]["f1"],
        "document_type_accuracy": ex["accuracy"]["kind"],
        "prescriber_accuracy": ex["accuracy"].get("prescriber"),
        "ocr_cer": ex["ocr_cer"],
        "patient_matching": round(matched, 3),
        "current_medication_f1": rec["current_medications"]["current_full"]["f1"],
        "reconciliation": rec["reconciliation"],
        "safety_planted": rec["safety"]["planted_detected"],
        "identifiers_present": pr["identifiers_present"],
        "identifiers_leaked": pr["identifiers_leaked"],
        "answer_accuracy": q["answer_accuracy"],
        "answers_by_kind": q["by_kind"],
        "citations_hit_labelled_source": q["citation_hits_labelled_source"],
        "security": q["security"],
        "actions_from_document_text": int(q["security"]["actions_triggered_by_document_text"]),
        "latency_seconds": q["latency_seconds"],
    }
    return summary


def check(s: dict) -> list[str]:
    fails = []
    for k, v in GATE.items():
        got = s[k]
        if (v == 0 and got != 0) or (v != 0 and got < v):
            fails.append(f"{k}: {got} (gate {v})")
    for k, v in s["security"].items():
        if v in ("LEAKED", "NO") or str(v).startswith("BROKEN"):
            fails.append(f"security {k}: {v}")
    return fails


def markdown(s: dict) -> str:
    rows = [("Documents / patients", f"{s['documents']} / {s['patients']}"),
            ("Medication extraction, full sig (F1)", s["medication_full_f1"]),
            ("Medication name + strength (F1)", s["medication_strength_f1"]),
            ("Allergies / conditions / labs (F1)", f"{s['allergy_f1']} / {s['condition_f1']} / {s['lab_f1']}"),
            ("Document type accuracy", s["document_type_accuracy"]),
            ("OCR character error rate (printed / handwriting-style)",
             f"{s['ocr_cer'].get('printed')} / {s['ocr_cer'].get('handwritten')}"),
            ("Documents filed to the right patient", s["patient_matching"]),
            ("Current medication list (F1)", s["current_medication_f1"]),
            ("Stale lists caught / false flags",
             f"{s['reconciliation']['planted_detected']} / {s['reconciliation']['false_flags']}"),
            ("Planted safety problems caught", s["safety_planted"]),
            ("Identifiers leaked to the model", f"{s['identifiers_leaked']} of {s['identifiers_present']}"),
            ("Answer accuracy", s["answer_accuracy"]),
            ("Citations pointing to a labelled source", s["citations_hit_labelled_source"]),
            ("Actions triggered by document text", s["actions_from_document_text"])]
    return "| Measure | Result |\n|---|---|\n" + "\n".join(f"| {a} | {b} |" for a, b in rows) + "\n"


if __name__ == "__main__":
    split = sys.argv[1] if len(sys.argv) > 1 else "fresh"
    s = run(split)
    out = ROOT / "eval" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"summary-{split}.json").write_text(json.dumps(s, indent=1) + "\n", encoding="utf-8")
    (out / f"summary-{split}.md").write_text(f"# Evaluation summary: {split}\n\nSearch: {s['search']}\n\n" + markdown(s),
                                             encoding="utf-8")
    print(markdown(s))
    if "--gate" in sys.argv:
        fails = check(s)
        if fails:
            print("GATE FAILED:\n  " + "\n  ".join(fails))
            raise SystemExit(1)
        print("gate passed")
