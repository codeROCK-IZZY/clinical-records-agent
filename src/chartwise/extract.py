"""Turn document text into clinical facts, each tied to the page and characters it was read from.

Rule- and dictionary-based, so it runs offline and every value can be traced to a quote. An optional language-model
pass (see llm_extract) can add facts, but only ones whose quote is found verbatim in the document.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any

from .ingest import ReadDocument
from .knowledge import ALLERGY_CLASSES, OTHER_ALLERGENS, condition_aliases, drug_aliases, lab_aliases
from .sig import STRENGTH, normalise_strength, parse_sig


@dataclass
class Fact:
    kind: str  # medication | med_event | allergy | condition | lab | vital | admission | imaging | prescriber
    value: dict[str, Any]
    page: int
    start: int
    end: int
    quote: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Extraction:
    kind: str
    date: str | None
    patient: dict[str, str | None]  # name, dob, mrn as written in the document header
    facts: list[Fact] = field(default_factory=list)
    no_known_allergies: bool = False

    def of(self, kind: str) -> list[Fact]:
        return [f for f in self.facts if f.kind == kind]


# ------------------------------------------------------------------------------------------------ vocabularies
_DRUGS = drug_aliases()
_DRUG_RX = re.compile(
    r"(?<![a-z])(" + "|".join(re.escape(k) for k in sorted(_DRUGS, key=len, reverse=True)) + r")(?![a-z])", re.IGNORECASE
)
_CONDS = condition_aliases()
# Short aliases (af, cap, gad…) only count in problem-list context, never in free text.
_SHORT = {k for k in _CONDS if len(k) <= 4}
_COND_RX = re.compile(
    r"(?<![a-z\-])(" + "|".join(re.escape(k) for k in sorted(_CONDS, key=len, reverse=True)) + r")(?![a-z\-])", re.IGNORECASE
)
_LABS = lab_aliases()
_ALLERGEN_WORDS = sorted(
    {w for ws in ALLERGY_CLASSES.values() for w in ws}
    | set(OTHER_ALLERGENS)
    | {"latex", "shellfish", "peanuts", "bee stings", "iodinated contrast", "eggs"},
    key=len,
    reverse=True,
)
_ALLERGEN_RX = re.compile(r"(?<![a-z])(" + "|".join(re.escape(w) for w in _ALLERGEN_WORDS) + r")(?![a-z])", re.IGNORECASE)

MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_DATE_RX = re.compile(
    rf"\b(?:({MONTHS})\s+(\d{{1,2}}),\s*(\d{{4}})|(\d{{1,2}})/(\d{{1,2}})/(\d{{4}})|(\d{{4}})-(\d{{2}})-(\d{{2}}))\b",
    re.IGNORECASE,
)


def parse_date(text: str) -> str | None:
    m = _DATE_RX.search(text)
    if not m:
        return None
    try:
        if m.group(1):
            return str(datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%B %d %Y").date())
        if m.group(4):
            return str(date(int(m.group(6)), int(m.group(4)), int(m.group(5))))
        return str(date(int(m.group(7)), int(m.group(8)), int(m.group(9))))
    except ValueError:
        return None


# ------------------------------------------------------------------------------------------------ classification
def classify(doc: ReadDocument) -> str:
    t = doc.text.lower()
    if doc.media == "fhir":
        return "fhir_bundle"
    if "discharge summary" in t or ("admitted" in t and "discharge" in t and "medication" in t):
        return "discharge_summary"
    if re.search(r"^\s*rx\b", t, re.M) and ("sig" in t or "disp" in t or "refills" in t):
        return "prescription"
    if "impression:" in t and ("exam:" in t or "findings:" in t):
        return "radiology_report"
    if ("laboratory" in t or "results" in t or "lab" in t) and re.search(r"reference|ref\b|analyte|result", t):
        return "lab_report"
    if re.search(r"\bdear\b|\breferring\b|kindly see|\bre:", t):
        return "referral_letter"
    if re.search(r"subjective|^\s*s:|assessment|a/p:", t, re.M):
        return "progress_note"
    return "other"


DATE_LABELS: dict[str, list[str]] = {
    "progress_note": [r"date of visit:", r"\bdos:"],
    "lab_report": [r"collected:"],
    "prescription": [r"^\s*date:"],
    "discharge_summary": [r"discharge date:", r"\bdischarged\b"],
    "radiology_report": [r"^\s*date:"],
    "referral_letter": [r"^"],
}


def document_date(kind: str, text: str, doc: ReadDocument) -> str | None:
    if kind == "fhir_bundle":
        ts = str(doc.structured.get("fhir", {}).get("timestamp", ""))[:10]
        return ts or None
    for label in DATE_LABELS.get(kind, []):
        m = re.search(label + r"[^\n]*", text, re.IGNORECASE | re.M)
        if m:
            found = parse_date(text[m.start() : m.start() + 120])
            if found:
                return found
    return parse_date(text)


# ------------------------------------------------------------------------------------------------ header identity
def header_identity(text: str, doc: ReadDocument) -> dict[str, str | None]:
    out: dict[str, str | None] = {"name": None, "dob": None, "mrn": None}
    if doc.media == "fhir":
        for e in doc.structured.get("fhir", {}).get("entry", []):
            r = e.get("resource", {})
            if r.get("resourceType") == "Patient":
                n = (r.get("name") or [{}])[0]
                out["name"] = f"{' '.join(n.get('given', []))} {n.get('family', '')}".strip()
                out["dob"] = r.get("birthDate")
                out["mrn"] = (r.get("identifier") or [{}])[0].get("value")
        return out
    head = text[:900]
    m = re.search(r"MRN[#:\s]*\s*(\d{6,10})", head, re.IGNORECASE)
    out["mrn"] = m.group(1) if m else None
    # OCR confuses I and l, so a later name part may start lower case ("Donna lyer"); matching is fuzzy anyway
    m = re.search(r"Patient:[ \t]*([A-Z][a-z'\-]+(?:[A-Z][a-z'\-]+| [A-Za-z][a-z'\-]+){1,2})", head)
    if m:
        out["name"] = m.group(1).strip()
    else:
        m = re.search(r"NAME:\s*([A-Z'\-]+),\s*([A-Z'\-]+)", head)
        if m:
            out["name"] = f"{m.group(2).title()} {m.group(1).title()}"
        else:
            m = re.search(r"Re:[ \t]*([A-Z][a-z'\-]+(?: [A-Z][a-z'\-]+){1,2}),", head)
            out["name"] = m.group(1) if m else None
    m = re.search(r"(?:DOB|D\.O\.B\.)[:\s]*([^\n]{6,20})", head)
    out["dob"] = parse_date(m.group(1)) if m else None
    return out


# ------------------------------------------------------------------------------------------------ medications
_STOP_LINE = re.compile(r"^\s*(?:stopped:|x\s)|\bdiscontinued\b|\bstop(?:ped)?\b", re.IGNORECASE)
_START_LINE = re.compile(r"^\s*(?:new:|\+\s|-?\s*start\b|initiated\b)|\(new\)", re.IGNORECASE)
_CHANGE_LINE = re.compile(r"^\s*(?:changed:|~\s)|\bincreased\b|\bdecreased\b|\bnow\s+\d", re.IGNORECASE)
_ALLERGY_LINE = re.compile(r"^\s*(?:allergies|allergy|nkda)\b", re.IGNORECASE)
_EVENT_SECTION = re.compile(r"^\s*(?:medication changes|changes this admission|plan|a/p:)", re.IGNORECASE)
_LIST_SECTION = re.compile(
    r"^\s*(?:medications|current meds|discharge med|discharge medications|current medications|meds:)", re.IGNORECASE
)
_OTHER_SECTION = re.compile(
    r"^\s*(?:subjective|objective|assessment|allergies|follow-up|hospital course|reason for|"
    r"f/u:|s:|o:|brief hospital course|principal dx|impression|findings)",
    re.IGNORECASE,
)


def _lines(text: str) -> list[tuple[int, str]]:
    out, pos = [], 0
    for ln in text.split("\n"):
        out.append((pos, ln))
        pos += len(ln) + 1
    return out


def _med_from_segment(seg: str, base: int, page: int, fuzzy: bool = False) -> list[Fact]:
    facts = []
    hits = [(h.start(), h.end(), _DRUGS[h.group(1).lower()]) for h in _DRUG_RX.finditer(seg)]
    if not hits and fuzzy:
        hits = _fuzzy_drugs(seg)
    # "BRAND (generic)": one mention, spanning both names
    keep: list[list[Any]] = []
    for st, en, drug in hits:
        if keep and keep[-1][2] == drug and st - keep[-1][1] < 4:
            keep[-1][1] = en + (1 if seg[en : en + 1] == ")" else 0)
            continue
        keep.append([st, en, drug])
    for i, (st, en, drug) in enumerate(keep):
        tail = seg[en : keep[i + 1][0] if i + 1 < len(keep) else len(seg)]
        sm = STRENGTH.search(tail[:40])
        strength = normalise_strength(sm.group(0)) if sm else None
        sig = parse_sig(tail[sm.end() :] if sm else tail)
        end = en + len(tail)
        facts.append(
            Fact(
                "medication",
                {
                    "drug": drug,
                    "strength": strength,
                    "dose": sig.dose,
                    "route": sig.route,
                    "frequency": sig.frequency,
                    "prn": sig.prn,
                },
                page,
                base + st,
                base + end,
                seg[st:end].strip(),
            )
        )
    return facts


def _edit(a: str, b: str, limit: int) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def _fuzzy_drugs(seg: str) -> list[tuple[int, int, str]]:
    """OCR-tolerant match for scanned pages: a word within 1 edit (2 for long names) of a known drug name."""
    out = []
    for m in re.finditer(r"[A-Za-z][A-Za-z\-]{4,}", seg):
        w = m.group(0).lower()
        best = None
        for alias, drug in _DRUGS.items():
            if " " in alias or len(alias) < 6:
                continue
            d = _edit(w, alias, 2)
            if d <= (2 if len(alias) >= 9 else 1) and (best is None or d < best[0]):
                best = (d, drug)
        if best:
            out.append((m.start(), m.end(), best[1]))
    return out


def medications(kind: str, page_no: int, text: str, fuzzy: bool = False) -> tuple[list[Fact], list[Fact]]:
    """Returns (medication list entries, medication events such as started/stopped/changed)."""
    meds: list[Fact] = []
    events: list[Fact] = []
    section = "none"
    lines = _lines(text)
    for idx, (pos, ln) in enumerate(lines):
        low = ln.strip().lower()
        if not low:
            continue
        if _ALLERGY_LINE.match(ln) or (section == "allergies" and not _LIST_SECTION.match(ln)):
            if _ALLERGY_LINE.match(ln) and ":" not in ln and len(low) < 15:
                section = "allergies"
            elif section == "allergies":
                section = "none"
            continue
        if _EVENT_SECTION.match(ln):
            section = "events"
            rest = ln.split(":", 1)[1] if ":" in ln and ln.lower().startswith("a/p") else ""
            if not rest.strip():
                continue
        elif _LIST_SECTION.match(ln):
            section = "list"
            rest = ln.split(":", 1)[1] if ":" in ln else ""
            if not rest.strip():
                continue
        elif _OTHER_SECTION.match(ln) and not _DRUG_RX.search(ln.split(":", 1)[-1] if ":" in ln else ""):
            section = "other"
            continue
        if not _DRUG_RX.search(ln) and not (fuzzy and _fuzzy_drugs(ln)):
            continue
        is_event = section == "events" or (
            kind != "fhir_bundle"
            and (_STOP_LINE.search(ln) or _START_LINE.search(ln) or _CHANGE_LINE.search(ln))
            and section != "list"
        )
        segs = [(0, ln)]
        if ";" in ln:  # prose lists: "Current medications: A 10 mg daily; B 5 mg twice daily."
            segs, off = [], 0
            for part in ln.split(";"):
                segs.append((off, part))
                off += len(part) + 1
        found: list[Fact] = []
        for off, seg in segs:
            found += _med_from_segment(seg, pos + off, page_no, fuzzy)
        # directions on the following line ("Rx Tramadol 50 mg" / "Take 1 tablet by mouth every 6 hours as needed")
        if len(found) == 1 and found[0].value.get("frequency") is None and idx + 1 < len(lines):
            npos, nxt = lines[idx + 1]
            sig = parse_sig(nxt)
            if sig.frequency and not _DRUG_RX.search(nxt):
                f = found[0]
                f.value.update({"dose": sig.dose, "route": sig.route, "frequency": sig.frequency, "prn": sig.prn})
                f.end = npos + len(nxt)
                f.quote = f"{f.quote} / {nxt.strip()}"
        if kind == "fhir_bundle":
            status = "stopped" if re.search(r"\((stopped|completed|not-taken|entered-in-error)\)", ln) else "active"
            for f in found:
                f.value["status"] = status
            meds += [f for f in found if f.value["status"] == "active"]
            continue
        if is_event:
            ev = (
                "stopped"
                if _STOP_LINE.search(ln)
                else "started"
                if _START_LINE.search(ln)
                else "changed"
                if _CHANGE_LINE.search(ln)
                else "mentioned"
            )
            for f in found:
                f.kind = "med_event"
                f.value = {"drug": f.value["drug"], "strength": f.value["strength"], "event": ev}
            events += found
        else:
            meds += found
    return meds, events


# ------------------------------------------------------------------------------------------------ allergies
def allergies(text: str, page_no: int) -> tuple[list[Fact], bool]:
    out: list[Fact] = []
    nka = False
    lines = _lines(text)
    for i, (pos, ln) in enumerate(lines):
        if not re.match(r"^\s*(?:allergies|allergy)\b", ln, re.IGNORECASE) and not ln.startswith("Allergy:"):
            continue
        body_pos, body = pos, ln
        m = re.match(r"^\s*(?:allergies|allergy)\s*[:\-]?\s*", ln, re.IGNORECASE)
        if m and not ln[m.end() :].strip() and i + 1 < len(lines):  # header line, content on the next line
            body_pos, body = lines[i + 1]
            m = None
        content_start = m.end() if m else 0
        content = body[content_start:]
        if re.search(r"\bnkda\b|no known (?:drug )?allergies", content, re.IGNORECASE):
            nka = True
            continue
        for part_m in re.finditer(r"[^,;]+", content):
            part = part_m.group(0).strip().rstrip(".")
            if not part:
                continue
            am = _ALLERGEN_RX.search(part)
            if not am:
                continue
            substance = am.group(1).lower()
            rm = re.search(r"\(([^)]+)\)", part)
            out.append(
                Fact(
                    "allergy",
                    {"substance": substance, "reaction": rm.group(1).lower() if rm else None},
                    page_no,
                    body_pos + content_start + part_m.start(),
                    body_pos + content_start + part_m.end(),
                    part,
                )
            )
    return out, nka


# ------------------------------------------------------------------------------------------------ conditions
def conditions(kind: str, text: str, page_no: int) -> list[Fact]:
    out: list[Fact] = []
    seen: set[str] = set()
    for pos, ln in _lines(text):
        if _ALLERGY_LINE.match(ln) or re.match(r"^\s*(?:indication|exam|impression)", ln, re.IGNORECASE):
            continue
        problem_context = bool(
            re.match(r"^\s*(?:-|#\d|\s+#\d|principal dx|admitted with|s:|pt here|.*presents for)", ln, re.IGNORECASE)
        ) or kind in ("referral_letter",)
        med_line = bool(_DRUG_RX.search(ln) or STRENGTH.search(ln))
        for m in _COND_RX.finditer(ln):
            alias = m.group(1).lower()
            if alias in _SHORT and (not problem_context or med_line):  # "1 cap PO" is a capsule, not pneumonia
                continue
            c = _CONDS[alias]
            if c.name in seen:
                continue
            seen.add(c.name)
            out.append(Fact("condition", {"name": c.name, "icd10": c.icd10}, page_no, pos + m.start(), pos + m.end(), ln.strip()))
    return out


# ------------------------------------------------------------------------------------------------ labs
_NUM = re.compile(r"^[<>]?\s*-?\d+(?:\.\d+)?$")


def labs(text: str, page_no: int, when: str | None) -> list[Fact]:
    out: list[Fact] = []
    header: dict[str, int] | None = None
    for pos, ln in _lines(text):
        cells = [c.strip() for c in ln.split("\t")] if "\t" in ln else re.split(r"\s{2,}", ln.strip())
        low = [c.lower() for c in cells]
        if any(c in ("test", "analyte") for c in low) and any(c in ("result", "value") for c in low):
            header = {}
            for i, c in enumerate(low):
                if c in ("test", "analyte"):
                    header["name"] = i
                elif c in ("result", "value"):
                    header["value"] = i
                elif c.startswith("unit"):
                    header["unit"] = i
                elif c.startswith("ref"):
                    header["ref"] = i
                elif c in ("flag", "h/l", "abn"):
                    header["flag"] = i
            continue
        if header is None or len(cells) < 2:
            continue
        name = cells[header.get("name", 0)].lower() if header.get("name", 0) < len(cells) else ""
        lab = _LABS.get(name)
        if lab is None:
            continue
        vi = header.get("value", 1)
        raw = cells[vi] if vi < len(cells) else ""
        if not _NUM.match(raw):
            continue
        value = float(raw.lstrip("<> "))
        val: float | int = int(value) if value.is_integer() and "." not in raw else value
        flag = cells[header["flag"]].strip().upper() if "flag" in header and header["flag"] < len(cells) else ""
        computed = "H" if lab.high is not None and value > lab.high else "L" if lab.low is not None and value < lab.low else ""
        out.append(
            Fact(
                "lab",
                {"name": lab.name, "value": val, "unit": lab.unit, "flag": flag or computed, "date": when},
                page_no,
                pos,
                pos + len(ln),
                ln.replace("\t", "  ").strip(),
            )
        )
    return out


# ------------------------------------------------------------------------------------------------ other facts
def other_facts(kind: str, text: str, page_no: int) -> list[Fact]:
    out: list[Fact] = []

    def add(kind_: str, value: dict[str, Any], m: re.Match[str]) -> None:
        out.append(Fact(kind_, value, page_no, m.start(), m.end(), m.group(0).strip()))

    m = re.search(r"(?:blood pressure|\bBP)\s*(\d{2,3}/\d{2,3})", text, re.IGNORECASE)
    if m:
        add("vital", {"name": "blood pressure", "value": m.group(1), "unit": "mmHg"}, m)
    m = re.search(r"(?:heart rate|\bHR)\s*(\d{2,3})", text, re.IGNORECASE)
    if m:
        add("vital", {"name": "heart rate", "value": int(m.group(1)), "unit": "bpm"}, m)
    m = re.search(r"(?:weight|\bWt)\s*(\d{2,3})\s*(?:lb|lbs)", text, re.IGNORECASE)
    if m:
        add("vital", {"name": "weight", "value": int(m.group(1)), "unit": "lb"}, m)
    if kind == "discharge_summary":
        m = re.search(r"(?:Admitted with|PRINCIPAL DX:)\s*([^\n.]+)", text, re.IGNORECASE)
        if m:
            reason = m.group(1).strip().lower()
            cm = _COND_RX.search(reason)
            add(
                "admission",
                {
                    "reason": _CONDS[cm.group(1).lower()].name if cm else reason,
                    "admitted": parse_date(text[max(0, text.lower().find("admi")) :][:80]),
                },
                m,
            )
        m = re.search(r"(?:Attending physician:|ATTENDING)\s*((?:DR\.|Dr\.)\s*[A-Za-z .'\-]+?)(?:\n|$)", text)
        if m:
            add("prescriber", {"role": "attending", "name": _title_name(m.group(1))}, m)
    if kind == "radiology_report":
        e = re.search(r"EXAM:\s*([^\n]+)", text)
        i = re.search(r"IMPRESSION:\s*([^\n]+)", text)
        if e and i:
            out.append(
                Fact(
                    "imaging",
                    {"exam": e.group(1).strip(), "impression": i.group(1).strip()},
                    page_no,
                    i.start(),
                    i.end(),
                    i.group(0).strip(),
                )
            )
    if kind == "prescription":
        m = re.search(r"(Dr\.?\s*[A-Z][a-z]+(?:\s*[A-Z][a-z]+)+)", text)
        if m:
            add("prescriber", {"role": "prescriber", "name": _title_name(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", m.group(1)))}, m)
        # an Rx line with no medicine we can read must go to a person, never be guessed
        for rm in re.finditer(r"^\s*Rx\b[ \t]*([^\n]*)", text, re.M):
            if not _DRUG_RX.search(rm.group(1)) and not _fuzzy_drugs(rm.group(1)):
                out.append(
                    Fact(
                        "needs_review",
                        {"reason": "medication line could not be read", "text": rm.group(1).strip()},
                        page_no,
                        rm.start(),
                        rm.end(),
                        rm.group(0).strip(),
                    )
                )
    if kind == "progress_note":
        m = re.search(r"(?:Provider:|ATTENDING:)\s*(Dr\.\s*[A-Za-z .'\-]+?)(?:\n|$)", text)
        if m:
            add("prescriber", {"role": "provider", "name": _title_name(m.group(1))}, m)
    return out


def _title_name(raw: str) -> str:
    raw = re.sub(r"\s+", " ", raw.strip())
    raw = re.sub(r"^dr\.?\s*", "Dr. ", raw, flags=re.IGNORECASE)
    parts = raw.split(" ")
    return " ".join(p if p == "Dr." else p.capitalize() for p in parts)


# ------------------------------------------------------------------------------------------------ entry point
def extract(doc: ReadDocument) -> Extraction:
    kind = classify(doc)
    full = doc.text
    when = document_date(kind, full, doc)
    ex = Extraction(kind=kind, date=when, patient=header_identity(full, doc))
    for page in doc.pages:
        meds, events = medications(kind, page.number, page.text, fuzzy=page.ocr_confidence is not None)
        ex.facts += meds + events
        al, nka = allergies(page.text, page.number)
        ex.facts += al
        ex.no_known_allergies = ex.no_known_allergies or nka
        if kind != "fhir_bundle":
            ex.facts += conditions(kind, page.text, page.number)
        if kind == "lab_report":
            ex.facts += labs(page.text, page.number, when)
        ex.facts += other_facts(kind, page.text, page.number)
    # prescriptions: the medication is prescribed by the document's prescriber
    pres = next((f.value["name"] for f in ex.of("prescriber")), None)
    for f in ex.of("medication"):
        f.value["source_date"] = when
        if pres:
            f.value["prescriber"] = pres
    return ex
