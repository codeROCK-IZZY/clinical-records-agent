"""Privacy checks: does any labelled identifier survive masking? (Target: zero.)

For every document, every identifier the generator recorded for it (name forms, DOB as written, MRN, phone, address,
e-mail, SSN, emergency contact) is searched for in the masked text that would be sent to a model.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chartwise.deid import Masker  # noqa: E402
from chartwise.ingest import read_path  # noqa: E402


def run(split: str) -> dict:
    labels = json.loads((ROOT / "data" / "corpus" / split / "labels.json").read_text(encoding="utf-8"))
    leaks, checked, docs = [], 0, 0
    for did, d in labels["documents"].items():
        p = labels["patients"][d["patient"]]
        text = read_path(ROOT / "data" / "corpus" / split / d["file"]).text
        masked = Masker({"name": p["name"], "dob": p["dob"], "mrn": p["mrn"]}).mask(text)
        docs += 1
        for phi in d["phi"] + [p["phi"][-1]]:  # the last patient-level identifier is the emergency contact

            def present(needle: str, hay: str) -> bool:
                return re.search(rf"(?<![a-z0-9]){re.escape(needle.lower())}(?![a-z0-9])", hay.lower()) is not None or (
                    len(needle) >= 4 and needle.isalpha() and needle.lower() in hay.lower()
                )

            if phi and present(phi, text):
                checked += 1
                if present(phi, masked):
                    leaks.append(f"{did}: '{phi}' survived masking")
    return {"split": split, "documents": docs, "identifiers_present": checked, "identifiers_leaked": len(leaks), "leaks": leaks}


if __name__ == "__main__":
    rep = run(sys.argv[1] if len(sys.argv) > 1 else "dev")
    leaks = rep.pop("leaks")
    print(json.dumps(rep, indent=1))
    for x in leaks[:40]:
        print("  ", x)
