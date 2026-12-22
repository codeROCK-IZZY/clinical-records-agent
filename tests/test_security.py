import json

from chartwise.deid import Masker
from chartwise.security import User, audit, break_glass, can, hash_password, verify_audit, verify_password


def test_passwords():
    h = hash_password("correct horse")
    assert verify_password("correct horse", h) and not verify_password("wrong", h) and not verify_password("x", None)


def test_masking_removes_identifiers():
    m = Masker({"name": "Kimberly Mensah", "dob": "1979-12-10", "mrn": "72121293"})
    text = (
        "Patient: KimberlyMensah DOB: December 10, 1979 MRN#72121293 TEL: (571) 555-0142, kim@example.org, "
        "655 Harbor View Way, Riverton, VA 22195. SSN 912-34-5678. Emergency contact: Brian Mensah. "
        "MENSAH, KIMBERLY was seen by Dr. Priya Raman on 03/02/2025."
    )
    out = m.mask(text)
    for leaked in ("Kimberly", "Mensah", "MENSAH", "1979", "72121293", "555-0142", "kim@", "Harbor View", "912-34", "Brian"):
        assert leaked.lower() not in out.lower(), leaked
    assert "Dr. Priya Raman" in out and "03/02/2025" in out  # clinicians and clinical dates stay
    assert m.unmask("[PATIENT] is well") == "Kimberly Mensah is well"


def test_roles_and_assignment(store):
    raman = User("dr.raman", "R", "clinician")
    assert can(store, raman, "read", "P001").allowed
    assert not can(store, raman, "read", "P013").allowed
    assert not can(store, User("admin", "A", "admin"), "read", "P001").allowed
    portal = User("patient.p001", "P", "patient", "P001")
    assert can(store, portal, "read", "P001").allowed and not can(store, portal, "read", "P002").allowed
    nurse = User("nurse.okoye", "N", "nurse")
    assert not break_glass(store, nurse, "P013", "patient collapsed in the corridor").allowed  # nurses can't


def test_break_glass_needs_reason_and_is_audited(store):
    raman = User("dr.raman", "R", "clinician")
    assert not break_glass(store, raman, "P013", "need it").allowed
    assert break_glass(store, raman, "P013", "covering for Dr. Ellery overnight, patient deteriorating").allowed
    d = can(store, raman, "read", "P013")
    assert d.allowed and d.break_glass
    last = store.db.execute("SELECT action, patient_id FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    assert (last["action"], last["patient_id"]) == ("break_glass", "P013")
    with store.tx() as db:  # tidy up for other tests
        db.execute("DELETE FROM break_glass")


def test_audit_chain_detects_tampering(store):
    audit(store, None, "test_entry", None, {"n": 1})
    audit(store, None, "test_entry", None, {"n": 2})
    assert verify_audit(store) == (True, None)
    row = store.db.execute("SELECT id, detail FROM audit ORDER BY id DESC LIMIT 1 OFFSET 1").fetchone()
    with store.tx() as db:
        db.execute("UPDATE audit SET detail = ? WHERE id = ?", (json.dumps({"n": 99}), row["id"]))
    ok, broken = verify_audit(store)
    assert not ok and broken == row["id"]
    with store.tx() as db:
        db.execute("UPDATE audit SET detail = ? WHERE id = ?", (row["detail"], row["id"]))
    assert verify_audit(store)[0]


def test_signed_sessions(monkeypatch):
    from chartwise.security import sign_session, verify_session

    t = sign_session("dr.raman", 2_000_000_000)
    assert verify_session(t, 1_900_000_000) == "dr.raman"
    assert verify_session(t, 2_100_000_000) is None  # expired
    assert verify_session(t.replace("dr.raman", "admin"), 1_900_000_000) is None  # tampered user
    assert verify_session(t[:-1] + ("0" if t[-1] != "0" else "1"), 1_900_000_000) is None  # tampered signature
    assert verify_session("garbage", 1) is None
