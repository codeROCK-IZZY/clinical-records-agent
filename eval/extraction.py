"""Score document reading and fact extraction against the corpus labels.

python eval/extraction.py dev      (the split used while building)
python eval/extraction.py test     (held out: run only to report)
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chartwise.extract import extract  # noqa: E402
from chartwise.ingest import read_path  # noqa: E402


def f1(tp: int, fp: int, fn: int) -> dict[str, float]:
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return {
        "precision": round(p, 3),
        "recall": round(r, 3),
        "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0,
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def cer(truth: str, got: str) -> float:
    a, b = truth.lower(), got.lower()
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / max(1, len(a))


def med_keys(meds: list[dict], level: str) -> Counter:
    if level == "drug":
        return Counter(m["drug"] for m in meds)
    if level == "strength":
        return Counter((m["drug"], m["strength"]) for m in meds)
    return Counter((m["drug"], m["strength"], m["dose"], m["route"], m["frequency"], bool(m["prn"])) for m in meds)


def score(gold: Counter, got: Counter, acc: dict[str, int]) -> None:
    acc["tp"] += sum((gold & got).values())
    acc["fp"] += sum((got - gold).values())
    acc["fn"] += sum((gold - got).values())


def run(split: str, verbose: bool = False) -> dict:
    labels = json.loads((ROOT / "data" / "corpus" / split / "labels.json").read_text(encoding="utf-8"))
    pats = labels["patients"]
    acc: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    simple: dict[str, list[bool]] = defaultdict(list)
    cers: dict[str, list[float]] = defaultdict(list)
    errors: list[str] = []
    for did, d in labels["documents"].items():
        doc = read_path(ROOT / "data" / "corpus" / split / d["file"])
        ex = extract(doc)
        facts = d["facts"]
        simple["kind"].append(ex.kind == d["kind"])
        if ex.kind != d["kind"]:
            errors.append(f"{did} kind {ex.kind} != {d['kind']}")
        simple["date"].append(ex.date == d["date"])
        if ex.date != d["date"]:
            errors.append(f"{did} date {ex.date} != {d['date']}")
        p = pats[d["patient"]]
        if p["mrn"] in doc.text:
            simple["patient_mrn"].append(ex.patient.get("mrn") == p["mrn"])
            if ex.patient.get("mrn") != p["mrn"]:
                errors.append(f"{did} mrn {ex.patient.get('mrn')} != {p['mrn']}")
        letters = lambda x: re.sub(r"[^a-z]", "", (x or "").lower())
        simple["patient_name_dob"].append(
            cer(letters(p["name"]), letters(ex.patient.get("name"))) * len(letters(p["name"])) <= 1
            and ex.patient.get("dob") in (p["dob"], None)
            and (ex.patient.get("dob") == p["dob"] or d["kind"] == "referral_letter")
        )
        if not simple["patient_name_dob"][-1]:
            errors.append(f"{did} identity {ex.patient} != {p['name']} {p['dob']}")
        got_meds = [f.value for f in ex.of("medication")]
        if "medications" in facts:
            gold = facts["medications"]
            if d["kind"] == "fhir_bundle":  # the pharmacy list only states drug + strength
                for lvl in ("drug", "strength"):
                    score(med_keys(gold, lvl), med_keys(got_meds, lvl), acc[f"med_{lvl}"])
            else:
                for lvl in ("drug", "strength", "full"):
                    score(med_keys(gold, lvl), med_keys(got_meds, lvl), acc[f"med_{lvl}"])
                miss, extra = (
                    med_keys(gold, "full") - med_keys(got_meds, "full"),
                    med_keys(got_meds, "full") - med_keys(gold, "full"),
                )
                if miss or extra:
                    errors.append(f"{did} meds missing {list(miss)} extra {list(extra)}")
        if "allergies" in facts:
            gold_a = Counter(a["substance"] for a in facts["allergies"])
            got_a = Counter(f.value["substance"] for f in ex.of("allergy"))
            score(gold_a, got_a, acc["allergy"])
            if gold_a != got_a:
                errors.append(f"{did} allergies {dict(got_a)} != {dict(gold_a)}")
            if not facts["allergies"]:
                simple["no_known_allergies"].append(ex.no_known_allergies or d["kind"] == "fhir_bundle")
        gold_c = (
            Counter(facts.get("conditions", []))
            if "conditions" in facts
            else Counter([facts["admission_reason"]])
            if "admission_reason" in facts
            else None
        )
        if gold_c is not None:
            got_c = Counter(f.value["name"] for f in ex.of("condition"))
            if d["kind"] == "discharge_summary":
                got_c = Counter(f.value["reason"] for f in ex.of("admission"))
            score(gold_c, got_c, acc["condition"])
            if gold_c != got_c:
                errors.append(f"{did} conditions got-gold {dict(got_c - gold_c)} gold-got {dict(gold_c - got_c)}")
        if "labs" in facts:
            gold_l = Counter((x["name"], float(x["value"])) for x in facts["labs"])
            got_l = Counter((f.value["name"], float(f.value["value"])) for f in ex.of("lab"))
            score(gold_l, got_l, acc["lab"])
            flags = {(x["name"]): x["flag"] for x in facts["labs"]}
            for f in ex.of("lab"):
                if f.value["name"] in flags:
                    simple["lab_flag"].append(f.value["flag"] == flags[f.value["name"]])
        if d["kind"] == "discharge_summary":
            gold_e = Counter(
                [("started", x) for x in facts["started"]]
                + [("stopped", x) for x in facts["stopped"]]
                + [("changed", x["drug"]) for x in facts["changed"]]
            )
            got_e = Counter((f.value["event"], f.value["drug"]) for f in ex.of("med_event"))
            score(gold_e, got_e, acc["med_event"])
            if gold_e != got_e:
                errors.append(f"{did} events got {dict(got_e)} gold {dict(gold_e)}")
        if d["kind"] == "prescription":
            got_p = next((f.value["name"] for f in ex.of("prescriber")), None)
            simple["prescriber"].append(got_p == facts["prescriber"])
            if got_p != facts["prescriber"]:
                errors.append(f"{did} prescriber {got_p} != {facts['prescriber']}")
            lines = doc.text.split("\n")
            for truth in d["ocr_truth_lines"]:
                best = min((cer(truth, re.sub(r"^Rx\s*", "", ln.strip())) for ln in lines), default=1.0)
                cers["handwritten" if facts["handwritten"] else "printed"].append(best)
        if d["kind"] == "radiology_report":
            got_i = next((f.value["impression"] for f in ex.of("imaging")), None)
            simple["imaging"].append(got_i == facts["impression"])
    report = {
        "split": split,
        "documents": len(labels["documents"]),
        "f1": {k: f1(**v) for k, v in sorted(acc.items())},
        "accuracy": {k: round(sum(v) / len(v), 3) for k, v in sorted(simple.items()) if v},
        "ocr_cer": {k: round(sum(v) / len(v), 4) for k, v in sorted(cers.items())},
        "ocr_lines": {k: len(v) for k, v in sorted(cers.items())},
    }
    if verbose:
        report["errors"] = errors
    return report


if __name__ == "__main__":
    split = sys.argv[1] if len(sys.argv) > 1 else "dev"
    rep = run(split, verbose="-v" in sys.argv)
    errs = rep.pop("errors", [])
    out = ROOT / "eval" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"extraction-{split}.json").write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
    for k, v in rep["f1"].items():
        print(f"{k:14s} precision {v['precision']:.3f}  recall {v['recall']:.3f}  F1 {v['f1']:.3f}  (fp {v['fp']}, fn {v['fn']})")
    print("accuracy:", rep["accuracy"])
    print("OCR character error rate:", rep["ocr_cer"], rep["ocr_lines"])
    for e in errs[:60]:
        print("  ", e)
    print(f"({len(errs)} error lines)")
