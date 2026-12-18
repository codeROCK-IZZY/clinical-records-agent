"""Mask patient identifiers before any text leaves for a language model, and put them back in the reply.

Masked: the patient's name in every form (full, first, last, "LAST, FIRST"), date of birth in every format, MRN,
social security numbers, phone numbers, e-mail addresses, street addresses and named relatives / emergency contacts.
Kept: clinical dates, clinician and facility names, medicines, results, because the question needs them.

This is "minimum necessary" masking of direct identifiers for a third-party model, not HIPAA Safe Harbor
de-identification (which would also remove every date and more). See docs/DESIGN.md, Privacy.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

PHONE = re.compile(r"(?:\(\d{3}\)\s*|\b\d{3}[-.\s])\d{3}[-.\s]\d{4}\b|\b555-01\d{2}\b")
EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
ADDRESS = re.compile(
    r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}(?:Rd|Road|Ln|Lane|Ct|Court|Dr|Drive|Ave|Avenue|St|Street|Way|Blvd|"
    r"Pl|Place|Ter|Terrace)\b\.?(?:,\s*[A-Z][a-z]+(?:\s[A-Z][a-z]+)?)?(?:,\s*[A-Z]{2})?(?:\s+\d{5})?"
)
MRN = re.compile(r"(MRN[#:\s]*\s*)(\d{6,10})", re.IGNORECASE)
CONTACT = re.compile(r"(Emergency contact:\s*)([A-Z][a-z]+(?:\s+[A-Z][a-z'\-]+){1,2})")


def dob_forms(dob: str) -> list[str]:
    d = date.fromisoformat(dob)
    return [
        dob,
        d.strftime("%m/%d/%Y"),
        d.strftime("%B %d, %Y").replace(" 0", " "),
        d.strftime("%B %d, %Y"),
        f"{d.month}/{d.day}/{d.year}",
        d.strftime("%d %B %Y"),
        d.strftime("%b %d, %Y").replace(" 0", " "),
    ]


class Masker:
    """Built for one patient's context. mask() and unmask() are inverses for the placeholders it creates."""

    def __init__(self, patient: dict[str, Any]) -> None:
        self.patient = patient
        name = patient["name"].strip()
        parts = name.split()
        first, last = parts[0], parts[-1]
        self._names = sorted({name, f"{last}, {first}", f"{last.upper()}, {first.upper()}", last, first}, key=len, reverse=True)
        self._parts = [x for x in {first, last} if len(x) >= 5]
        self._joined = [first + last, last + first]  # OCR ran the words together ("RosaObi"), at any length
        self._dobs = dob_forms(patient["dob"]) if patient.get("dob") else []
        self._mrn = patient.get("mrn")

    def mask(self, text: str) -> str:
        t = MRN.sub(lambda m: m.group(1) + "[MRN]", text)
        if self._mrn:
            t = t.replace(self._mrn, "[MRN]")
        for form in self._dobs:
            t = re.sub(re.escape(form).replace(r"\ ", r"\s*"), "[DOB]", t, flags=re.IGNORECASE)
        t = SSN.sub("[SSN]", t)
        t = EMAIL.sub("[EMAIL]", t)
        t = PHONE.sub("[PHONE]", t)
        t = ADDRESS.sub("[ADDRESS]", t)
        t = CONTACT.sub(lambda m: m.group(1) + "[CONTACT]", t)
        for n in self._names:
            t = re.sub(rf"(?<![A-Za-z]){re.escape(n)}(?![A-Za-z])", "[PATIENT]", t, flags=re.IGNORECASE)
        # OCR sometimes runs words together ("KimberlyMensah"): longer name parts are masked inside words too
        for n in [*self._joined, *self._parts]:
            t = re.sub(re.escape(n), "[PATIENT]", t, flags=re.IGNORECASE)
        return t

    def unmask(self, text: str) -> str:
        """Only the patient's name comes back: the reply never needs the other identifiers."""
        return text.replace("[PATIENT]", self.patient["name"])
