import pytest

from chartwise.extract import extract
from chartwise.ingest import UnsupportedDocument, read_bytes, sniff
from chartwise.sig import normalise_strength, parse_sig


@pytest.mark.parametrize(
    "text,dose,route,freq,prn",
    [
        ("take 1 tablet by mouth twice daily", "1 tablet", "oral", "twice daily", False),
        ("1 tab PO BID", "1 tablet", "oral", "twice daily", False),
        ("i tab p.o. q.h.s.", "1 tablet", "oral", "at bedtime", False),
        ("2 puffs INH Q4-6H PRN", "2 puffs", "inhaled", "every 4-6 hours as needed", True),
        ("18 units SC QHS", "18 units", "subcutaneous", "at bedtime", False),
        ("Take1tabletbymoutha+bedtime", "1 tablet", "oral", "at bedtime", False),  # OCR dropped the spaces
    ],
)
def test_sig(text, dose, route, freq, prn):
    s = parse_sig(text)
    assert (s.dose, s.route, s.frequency, s.prn) == (dose, route, freq, prn)


def test_strength_units():
    assert normalise_strength("90mcg/actuation") == "90 mcg/actuation"
    assert normalise_strength("800-160 MG") == "800-160 mg"
    assert normalise_strength("100 units/mL") == "100 units/mL"


def test_sniff_by_content_not_name():
    assert sniff(b"%PDF-1.7 ...") == "pdf"
    assert sniff(b'{"resourceType": "Bundle", "entry": []}') == "fhir"
    with pytest.raises(UnsupportedDocument):
        sniff(b'{"hello": 1}')
    with pytest.raises(UnsupportedDocument):
        read_bytes(b"")


NOTE = """Oakridge Family Medicine
Patient: Ada Lovelace    DOB: December 10, 1950    MRN: 12345678
Date of visit: March 3, 2025
Provider: Dr. Grace Whitmore

ALLERGIES
penicillin (hives), latex (contact dermatitis)

MEDICATIONS
- Lipitor (atorvastatin) 40 mg: take 1 tablet by mouth at bedtime
- FLOMAX (tamsulosin) 0.4 MG: 1 cap PO QHS

ASSESSMENT
- hyperlipidemia
- essential hypertension
"""


def test_progress_note_facts():
    ex = extract(read_bytes(NOTE.encode()))
    assert ex.kind == "progress_note" and ex.date == "2025-03-03"
    assert ex.patient == {"name": "Ada Lovelace", "dob": "1950-12-10", "mrn": "12345678"}
    meds = {f.value["drug"]: f.value for f in ex.of("medication")}
    assert meds["atorvastatin"]["strength"] == "40 mg" and meds["atorvastatin"]["frequency"] == "at bedtime"
    assert meds["tamsulosin"]["dose"] == "1 capsule"
    assert {f.value["substance"] for f in ex.of("allergy")} == {"penicillin", "latex"}
    conds = {f.value["name"] for f in ex.of("condition")}
    assert conds == {"hyperlipidemia", "essential hypertension"}  # "1 cap PO" is a capsule, not pneumonia
    assert all(NOTE[f.start : f.end].strip() for f in ex.facts if f.kind == "medication")  # spans point into the text


def test_unreadable_rx_line_goes_to_review():
    text = (
        "Oakridge Family Medicine\nDr. Priya Raman NPI 1234567890\nPatient: Ada Lovelace\nRx   LNMG\nSig: 1 cap PO QD\nDisp: #30"
    )
    ex = extract(read_bytes(text.encode()))
    assert ex.kind == "prescription"
    assert ex.of("needs_review") and not ex.of("medication")
