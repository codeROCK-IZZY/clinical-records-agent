"""Score the assembled patient record: patient matching, current medication list, reconciliation, safety alerts.

python eval/record.py dev
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))

from extraction import f1  # noqa: E402

from chartwise import record  # noqa: E402
from chartwise.record import MedStatus  # noqa: E402
from chartwise.seed import build  # noqa: E402
from chartwise.store import Store  # noqa: E402


def alerts_from_truth(p: dict) -> set[tuple[str, tuple[str, ...]]]:
    """The alerts the rules should raise if extraction were perfect (truth list + truth allergies + truth labs)."""
    meds = [
        MedStatus(m["drug"], "active", m["strength"], m["dose"], m["route"], m["frequency"], m["prn"], None, None)
        for m in p["current_medications"]
    ]
    allergies = [{"value": a, "doc_id": "", "doc_kind": "", "doc_date": None, "page": 1, "quote": ""} for a in p["allergies"]]
    labs = [{"value": x, "doc_id": "", "doc_kind": "", "doc_date": x["date"], "page": 1, "quote": ""} for x in p["labs"]]
    return {(a.kind, tuple(sorted(a.drugs))) for a in record.safety(meds, allergies, labs)}


def run(split: str, db: Path | None = None, rebuild: bool = True) -> dict:
    labels = json.loads((ROOT / "data" / "corpus" / split / "labels.json").read_text(encoding="utf-8"))
    db = db or ROOT / "var" / f"eval-{split}.sqlite"
    store = build(split, db, progress=False) if rebuild or not db.exists() else Store(db)
    # patient matching
    rows = {r["id"]: dict(r) for r in store.db.execute("SELECT id, patient_id, match_method, status FROM documents")}
    matched = Counter()
    for did, d in labels["documents"].items():
        got = rows[did]
        matched["correct" if got["patient_id"] == d["patient"] else "unmatched" if got["patient_id"] is None else "wrong"] += 1
        matched[got["match_method"]] += 1
    acc = {k: {"tp": 0, "fp": 0, "fn": 0} for k in ("current_drug", "current_strength", "current_full")}
    rec = {"planted_found": 0, "planted": 0, "flagged": 0, "false": 0}
    saf = {"planted_found": 0, "planted": 0, "tp": 0, "fp": 0, "fn": 0}
    errors: list[str] = []
    for pid, p in labels["patients"].items():
        facts = store.facts(pid)
        meds = record.medications(facts)
        current = record.current_medications(meds)
        gold = p["current_medications"]
        keys = {
            "current_drug": lambda m: m["drug"] if isinstance(m, dict) else m.drug,
            "current_strength": lambda m: (m["drug"], m["strength"]) if isinstance(m, dict) else (m.drug, m.strength),
            "current_full": lambda m: (
                (m["drug"], m["strength"], m["frequency"]) if isinstance(m, dict) else (m.drug, m.strength, m.frequency)
            ),
        }
        for k, fn in keys.items():
            g, c = Counter(fn(m) for m in gold), Counter(fn(m) for m in current)
            acc[k]["tp"] += sum((g & c).values())
            acc[k]["fp"] += sum((c - g).values())
            acc[k]["fn"] += sum((g - c).values())
            if k == "current_full" and g != c:
                errors.append(f"{pid} current: missing {list(g - c)} extra {list(c - g)}")
        disc = record.reconcile(facts)
        stale = p["planted"]["stale_list"]
        if stale:
            rec["planted"] += 1
            want = "listed_but_stopped" if stale["kind"] == "listed but stopped" else "different_dose"
            hit = any(x.drug == stale["drug"] and x.kind == want for x in disc)
            rec["planted_found"] += hit
            if not hit:
                errors.append(f"{pid} reconcile missed {stale} got {[(x.drug, x.kind) for x in disc]}")
        for x in disc:
            rec["flagged"] += 1
            if not (stale and x.drug == stale["drug"]):
                rec["false"] += 1
                errors.append(f"{pid} reconcile false: {x.message}")
        allergies = store.facts(pid, ("allergy",))
        # one allergy per substance (many documents repeat the list)
        seen, uniq = set(), []
        for a in allergies:
            if a["value"]["substance"] not in seen:
                seen.add(a["value"]["substance"])
                uniq.append(a)
        alerts = record.safety(current, uniq, store.facts(pid, ("lab",)))
        got = {(a.kind, tuple(sorted(a.drugs))) for a in alerts}
        truth = alerts_from_truth(p)
        saf["tp"] += len(got & truth)
        saf["fp"] += len(got - truth)
        saf["fn"] += len(truth - got)
        if got != truth:
            errors.append(f"{pid} alerts extra {got - truth} missing {truth - got}")
        for kind, val in (
            ("interaction", p["planted"]["interaction"]),
            ("allergy_conflict", p["planted"]["allergy_conflict"]),
            ("duplicate_therapy", p["planted"]["duplicate"]),
        ):
            active = {m["drug"] for m in p["current_medications"]}
            if not val or not (set(val) <= active or (kind == "allergy_conflict" and val[0] in active)):
                continue  # the planted pair was later stopped: nothing to alert on now
            saf["planted"] += 1
            drugs = set(val)
            found = any(
                a.kind == kind and (drugs <= set(a.drugs) or (kind == "allergy_conflict" and val[0] in a.drugs)) for a in alerts
            )
            saf["planted_found"] += found
            if not found:
                errors.append(f"{pid} planted {kind} {val} not raised")
    report = {
        "split": split,
        "documents": len(labels["documents"]),
        "patients": len(labels["patients"]),
        "patient_matching": dict(matched),
        "current_medications": {k: f1(**v) for k, v in acc.items()},
        "reconciliation": {
            "planted_detected": f"{rec['planted_found']}/{rec['planted']}",
            "flags": rec["flagged"],
            "false_flags": rec["false"],
        },
        "safety": {
            "planted_detected": f"{saf['planted_found']}/{saf['planted']}",
            "vs_rules_on_true_record": f1(saf["tp"], saf["fp"], saf["fn"]),
        },
        "errors": errors,
    }
    return report


if __name__ == "__main__":
    split = sys.argv[1] if len(sys.argv) > 1 else "dev"
    rep = run(split, rebuild="--reuse" not in sys.argv)
    errs = rep.pop("errors")
    out = ROOT / "eval" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"record-{split}.json").write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rep, indent=1))
    for e in errs[:50]:
        print("  ", e)
    print(f"({len(errs)} error lines)")
