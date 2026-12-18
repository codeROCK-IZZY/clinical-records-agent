from chartwise import record
from chartwise.record import MedStatus


def row(kind, value, doc, doc_kind, date):
    return {"kind": kind, "value": value, "doc_id": doc, "doc_kind": doc_kind, "doc_date": date, "page": 1, "quote": "q"}


def med(drug, strength, doc, kind, date, **kw):
    return row("medication", {"drug": drug, "strength": strength, "frequency": "once daily"} | kw, doc, kind, date)


FACTS = [
    med("lisinopril", "10 mg", "D1", "progress_note", "2024-01-01"),
    med("lisinopril", "20 mg", "D2", "prescription", "2024-03-01", prescriber="Dr. A"),
    med("omeprazole", "20 mg", "D1", "progress_note", "2024-01-01"),
    row("med_event", {"drug": "omeprazole", "strength": None, "event": "stopped"}, "D3", "discharge_summary", "2024-05-01"),
    med("omeprazole", "20 mg", "D4", "fhir_bundle", "2024-06-01"),  # pharmacy list after the stop
    med("lisinopril", "10 mg", "D4", "fhir_bundle", "2024-06-01"),  # pharmacy list with the old dose
    med("lisinopril", "10 mg", "D0", "referral_letter", "2024-02-01"),  # older letter: history, not a discrepancy
]


def test_current_list_and_history():
    meds = record.medications(FACTS)
    assert meds["lisinopril"].status == "active" and meds["lisinopril"].strength == "20 mg"
    assert meds["lisinopril"].prescriber == "Dr. A"
    assert [h["event"] for h in meds["lisinopril"].history] == ["started", "changed"]
    assert meds["omeprazole"].status == "stopped"


def test_reconcile_is_time_aware():
    found = {(d.drug, d.kind) for d in record.reconcile(FACTS)}
    assert found == {("omeprazole", "listed_but_stopped"), ("lisinopril", "different_dose")}


def test_safety_rules():
    cur = [
        MedStatus("warfarin", "active", "5 mg", None, None, None, False, None, None),
        MedStatus("ibuprofen", "active", "400 mg", None, None, None, False, None, None),
        MedStatus("amoxicillin", "active", "875 mg", None, None, None, False, None, None),
        MedStatus("atorvastatin", "active", "40 mg", None, None, None, False, None, None),
        MedStatus("simvastatin", "active", "20 mg", None, None, None, False, None, None),
    ]
    allergies = [row("allergy", {"substance": "penicillin", "reaction": "hives"}, "D1", "progress_note", "2024-01-01")]
    kinds = {(a.kind, tuple(a.drugs)) for a in record.safety(cur, allergies, [])}
    assert ("interaction", ("ibuprofen", "warfarin")) in kinds
    assert ("allergy_conflict", ("amoxicillin", "penicillin")) in kinds
    assert ("duplicate_therapy", ("atorvastatin", "simvastatin")) in kinds
