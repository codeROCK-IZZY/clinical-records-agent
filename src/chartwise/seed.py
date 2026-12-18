"""Build a database from a corpus split: the patient registry, every document (matched to its patient automatically,
never by folder), and demo accounts for each role.

python -m chartwise.seed dev var/dev.sqlite
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

from .security import hash_password
from .store import Store

ROOT = Path(__file__).resolve().parents[2]

DEMO_PASSWORD = "chartwise-demo"  # demo accounts only; printed on the sign-in page of the local demo


def build(split: str, db_path: str | Path, progress: bool = True, only: set[str] | None = None) -> Store:
    db_path = Path(db_path)
    if db_path.exists():
        db_path.unlink()
    for extra in ("-wal", "-shm"):
        Path(str(db_path) + extra).unlink(missing_ok=True)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    store = Store(db_path)
    corpus = ROOT / "data" / "corpus" / split
    labels = json.loads((corpus / "labels.json").read_text(encoding="utf-8"))
    pids = sorted(p for p in labels["patients"] if only is None or p in only)
    for pid in pids:
        p = labels["patients"][pid]
        store.add_patient(pid, p["name"], p["dob"], p["mrn"], p["sex"])
    # Demo accounts: two clinicians share the panel, a nurse covers a ward, the first patient has a portal login.
    half = len(pids) // 2
    accounts = [
        ("dr.raman", "Dr. Priya Raman", "clinician", None, pids[:half]),
        ("dr.ellery", "Dr. Marcus Ellery", "clinician", None, pids[half:]),
        ("nurse.okoye", "Nurse Adaeze Okoye", "nurse", None, pids[: max(1, half // 2)]),
        ("patient." + pids[0].lower(), labels["patients"][pids[0]]["name"], "patient", pids[0], []),
        ("admin", "Records Administrator", "admin", None, []),
    ]
    with store.tx() as db:
        for uid, display, role, patient_id, assigned in accounts:
            db.execute(
                "INSERT INTO users (id, display, role, password, patient_id) VALUES (?,?,?,?,?)",
                (uid, display, role, hash_password(DEMO_PASSWORD), patient_id),
            )
            for a in assigned:
                db.execute("INSERT INTO assignments VALUES (?,?)", (uid, a))
    files = ROOT / "var" / "files"
    files.mkdir(parents=True, exist_ok=True)
    docs = [(did, d) for did, d in sorted(labels["documents"].items()) if d["patient"] in pids]
    for i, (did, d) in enumerate(docs):
        data = (corpus / d["file"]).read_bytes()
        store.add_document(data, Path(d["file"]).name, "import", doc_id=did)
        (files / hashlib.sha256(data).hexdigest()).write_bytes(data)  # the original, for "open source document"
        if progress and (i + 1) % 40 == 0:
            print(f"  {i + 1}/{len(docs)} documents", flush=True)
    return store


if __name__ == "__main__":
    s = build(sys.argv[1] if len(sys.argv) > 1 else "dev", sys.argv[2] if len(sys.argv) > 2 else ROOT / "var" / "dev.sqlite")
    print("ready:", s.path)
