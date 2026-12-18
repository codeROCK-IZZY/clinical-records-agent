"""Parse medication strengths and directions ("sigs") into a normalised form.

"1 tab PO BID", "take 1 tablet by mouth twice daily" and "i tab p.o. b.i.d." all become
dose="1 tablet", route="oral", frequency="twice daily", prn=False.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STRENGTH = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?(?:\s*-\s*\d+(?:\.\d+)?)?)\s*"
    r"(mcg/actuation|units?/ml|mg|mcg|g|ml|units?)(?![a-z/])",
    re.IGNORECASE,
)

# Order matters: longer / more specific patterns first.
FREQUENCIES: list[tuple[str, str]] = [
    (r"\bq\s*4\s*(?:-|to)\s*6\s*h(?:ours?|rs?)?\b|every 4\s*(?:-|to)\s*6 hours", "every 4-6 hours"),
    (r"\bq\s*6\s*h(?:ours?|rs?)?\b|every 6 hours", "every 6 hours"),
    (r"\bq\s*8\s*h(?:ours?|rs?)?\b|every 8 hours", "every 8 hours"),
    (r"\bq\s*12\s*h(?:ours?|rs?)?\b|every 12 hours", "twice daily"),
    (r"\bq\.?\s*h\.?\s*s\.?(?![a-z])|\bat bedtime\b|\bnightly\b|\bevery night\b|\bat night\b", "at bedtime"),
    (r"\bt\.?\s*i\.?\s*d\.?(?![a-z])|\bthree times (?:a |per )?day\b|\bthree times daily\b", "three times daily"),
    (r"\bq\.?\s*i\.?\s*d\.?(?![a-z])|\bfour times (?:a |per )?day\b|\bfour times daily\b", "four times daily"),
    (r"\bb\.?\s*i\.?\s*d\.?(?![a-z])|\btwice (?:a |per )?day\b|\btwice daily\b", "twice daily"),
    (r"\bonce (?:a |per )?week\b|\bonce weekly\b|\bweekly\b|\bq\s*week\b", "once weekly"),
    (
        r"\bq\.?\s*d\.?(?![a-z])|\bdaily\b|\bonce (?:a |per )?day\b|\bonce daily\b|\bevery (?:morning|day)\b|\bq\s*am\b",
        "once daily",
    ),
]
_FREQ = [(re.compile(p, re.IGNORECASE), f) for p, f in FREQUENCIES]
_PRN = re.compile(r"\bp\.?\s*r\.?\s*n\.?(?![a-z])|\bas needed\b|\bif needed\b", re.IGNORECASE)
_ROUTES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bby mouth\b|\bp\.?\s*o\.?(?![a-z])|\borally\b|\boral\b", re.IGNORECASE), "oral"),
    (re.compile(r"\bby inhalation\b|\binhaled\b|\binh\b|\binhale\b", re.IGNORECASE), "inhaled"),
    (
        re.compile(r"\bunder the skin\b|\bsubcutaneous(?:ly)?\b|\bs\.?\s*c\.?(?![a-z])|\bsubq\b|\bsq\b", re.IGNORECASE),
        "subcutaneous",
    ),
    (re.compile(r"\btopical(?:ly)?\b|\bapply\b", re.IGNORECASE), "topical"),
]
_UNIT_WORDS = {
    "tab": "tablet",
    "tabs": "tablet",
    "tablet": "tablet",
    "tablets": "tablet",
    "cap": "capsule",
    "caps": "capsule",
    "capsule": "capsule",
    "capsules": "capsule",
    "puff": "puff",
    "puffs": "puffs",
    "unit": "units",
    "units": "units",
    "spray": "spray",
    "sprays": "sprays",
    "ml": "mL",
}
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4"}
_DOSE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?|i{1,3}|iv)\s*(tabs?|tablets?|caps?|capsules?|puffs?|units?|sprays?|ml)\b", re.IGNORECASE
)


_COMPACT_FREQ = [
    ("every4to6hours", "every 4-6 hours"),
    ("every6hours", "every 6 hours"),
    ("atbedtime", "at bedtime"),
    ("threetimesdaily", "three times daily"),
    ("twicedaily", "twice daily"),
    ("oncedaily", "once daily"),
]


def _near_substring(phrase: str, text: str) -> bool:
    """True when text contains phrase with at most one character wrong (OCR: "a+bedtime" for "atbedtime")."""
    n = len(phrase)
    for size in (n - 1, n, n + 1):
        for i in range(0, max(1, len(text) - size + 1)):
            if _lev1(phrase, text[i : i + size]):
                return True
    return False


def _lev1(a: str, b: str) -> bool:
    """Levenshtein distance <= 1 (one substitution, insertion or deletion)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=False)) == 1
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1 :]


@dataclass(frozen=True)
class Sig:
    dose: str | None
    route: str | None
    frequency: str | None
    prn: bool


def normalise_strength(raw: str) -> str:
    m = STRENGTH.search(raw)
    if not m:
        return raw.strip()
    num = re.sub(r"\s*-\s*", "-", m.group(1))
    unit = m.group(2).lower()
    unit = {"units/ml": "units/mL", "unit/ml": "units/mL", "ml": "mL", "unit": "units"}.get(unit, unit)
    return f"{num} {unit}"


def parse_sig(text: str) -> Sig:
    t = " " + text + " "
    dose = None
    m = _DOSE.search(t)
    if m:
        n = _ROMAN.get(m.group(1).lower(), m.group(1))
        unit = _UNIT_WORDS[m.group(2).lower()]
        if unit == "puff" and n != "1":
            unit = "puffs"
        if unit == "puffs" and n == "1":
            unit = "puff"
        dose = f"{n} {unit}"
    route = next((r for rx, r in _ROUTES if rx.search(t)), None)
    prn = bool(_PRN.search(t))
    freq = next((f for rx, f in _FREQ if rx.search(t)), None)
    if freq is None and re.search(r"[a-z]{12,}", t, re.IGNORECASE):  # OCR dropped the spaces: "take1tabletbymouthatbedtime"
        compact = re.sub(r"[^a-z0-9]", "", t.lower())
        freq = next((f for phrase, f in _COMPACT_FREQ if _near_substring(phrase, compact)), None)
        route = route or ("oral" if _near_substring("bymouth", compact) else None)
        prn = prn or _near_substring("asneeded", compact)
        if dose is None:
            dm = re.search(r"(\d+)(tablet|capsule|tab|cap|puffs?)", compact)
            if dm:
                dose = f"{dm.group(1)} {_UNIT_WORDS[dm.group(2)]}"
    if prn and freq in ("every 6 hours", "every 4-6 hours", "every 8 hours"):
        freq = f"{freq} as needed"
    return Sig(dose, route, freq, prn)
