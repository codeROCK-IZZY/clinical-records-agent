"""Assemble one patient's longitudinal record from the facts of every document, and check it.

- Current medications come from the most recent clinical source for each drug; a pharmacy (FHIR) list is evidence
  of what was dispensed, not what the clinician intends, so it never decides the current dose on its own.
- Reconciliation is time-aware: a list is only "wrong" if it contradicts what the chart said on that list's own
  date. An older note listing an older dose is history, not a discrepancy.
- Safety checks (allergy, interaction, duplicate therapy, lab-based) are rule-based and cite their rule source.
  They support a clinician's review; they are not clinical advice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .knowledge import ALLERGY_CLASSES, CROSS_REACTIVE, DRUG_BY_NAME, INTERACTIONS, LAB_BY_NAME

CLINICAL_LIST_KINDS = {"progress_note", "discharge_summary", "referral_letter", "prescription"}


@dataclass
class Evidence:
    doc_id: str
    kind: str  # document kind
    date: str | None
    page: int
    quote: str
    start: int = 0
    end: int = 0

    def cite(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "kind": self.kind,
            "date": self.date,
            "page": self.page,
            "quote": self.quote,
            "start": self.start,
            "end": self.end,
        }


@dataclass
class MedStatus:
    drug: str
    status: str  # active | stopped
    strength: str | None
    dose: str | None
    route: str | None
    frequency: str | None
    prn: bool
    prescriber: str | None
    since: str | None
    history: list[dict[str, Any]] = field(default_factory=list)  # [{date, event, strength, frequency, evidence}]
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class Alert:
    kind: str  # allergy_conflict | interaction | duplicate_therapy | cross_reactivity | lab
    severity: str  # major | moderate | caution
    drugs: list[str]
    message: str
    source: str
    evidence: list[Evidence] = field(default_factory=list)


@dataclass
class Discrepancy:
    drug: str
    kind: str  # listed_but_stopped | different_dose | missing_from_list
    message: str
    listed: str | None
    current: str | None
    evidence: list[Evidence] = field(default_factory=list)


def _ev(row: dict[str, Any]) -> Evidence:
    return Evidence(
        row["doc_id"], row["doc_kind"], row["doc_date"], row["page"], row["quote"], row.get("start", 0), row.get("end", 0)
    )


def _date_key(d: str | None) -> str:
    return d or "0000-00-00"


# ---------------------------------------------------------------------------------------------------- medications
def medications(facts: list[dict[str, Any]], providers: dict[str, str] | None = None) -> dict[str, MedStatus]:
    """facts: rows with keys kind, value, doc_id, doc_kind, doc_date, page, quote. providers: doc_id -> the clinician
    who wrote that note, used as the prescriber when no prescription document exists for a medicine."""
    by_drug: dict[str, list[dict[str, Any]]] = {}
    for f in facts:
        if f["kind"] in ("medication", "med_event") and f["doc_kind"] != "fhir_bundle":
            by_drug.setdefault(f["value"]["drug"], []).append(f)
    out: dict[str, MedStatus] = {}
    for drug, rows in by_drug.items():
        # order by document date; within a date, a list entry (state) wins over a plan line, and a stop wins last
        order = {"medication": 1, "started": 0, "changed": 0, "mentioned": 0, "stopped": 2}
        rows.sort(
            key=lambda r: (
                _date_key(r["doc_date"]),
                order.get(r["value"].get("event", "medication") if r["kind"] == "med_event" else "medication", 1),
            )
        )
        status, last_list = "active", None
        history: list[dict[str, Any]] = []
        prev_strength = None
        for r in rows:
            v = r["value"]
            ev = v.get("event") if r["kind"] == "med_event" else None
            if ev == "stopped":
                status = "stopped"
                history.append({"date": r["doc_date"], "event": "stopped", "evidence": _ev(r)})
                continue
            if r["kind"] == "medication":
                status = "active"
                last_list = r
                if prev_strength is None:
                    history.append(
                        {
                            "date": r["doc_date"],
                            "event": "started",
                            "strength": v.get("strength"),
                            "frequency": v.get("frequency"),
                            "evidence": _ev(r),
                        }
                    )
                elif v.get("strength") and v.get("strength") != prev_strength:
                    history.append(
                        {
                            "date": r["doc_date"],
                            "event": "changed",
                            "from": prev_strength,
                            "strength": v.get("strength"),
                            "frequency": v.get("frequency"),
                            "evidence": _ev(r),
                        }
                    )
                prev_strength = v.get("strength") or prev_strength
            elif ev == "changed" and v.get("strength") and prev_strength and v["strength"] != prev_strength:
                # a dose change stated as an event (a discharge summary's "CHANGED:" line)
                history.append(
                    {
                        "date": r["doc_date"],
                        "event": "changed",
                        "from": prev_strength,
                        "strength": v["strength"],
                        "evidence": _ev(r),
                    }
                )
                prev_strength = v["strength"]
        if last_list is None:
            continue
        v = last_list["value"]
        stop_date = next((h["date"] for h in reversed(history) if h["event"] == "stopped"), None)
        if status == "stopped" and stop_date and _date_key(last_list["doc_date"]) > _date_key(stop_date):
            status = "active"  # restarted after the stop
        evidence = [_ev(last_list), *[h["evidence"] for h in history if h["event"] == "stopped"][-1:]]
        out[drug] = MedStatus(
            drug,
            status,
            v.get("strength"),
            v.get("dose"),
            v.get("route"),
            v.get("frequency"),
            bool(v.get("prn")),
            v.get("prescriber"),
            history[0]["date"] if history else None,
            history,
            evidence if status == "stopped" else [_ev(last_list)],
        )
        # who prescribed it: the prescription document for this drug, if one exists; otherwise whoever wrote the
        # note in which it first appears
        rx = [r for r in rows if r["doc_kind"] == "prescription" and r["value"].get("prescriber")]
        if rx:
            out[drug].prescriber = rx[-1]["value"]["prescriber"]
        elif providers:
            out[drug].prescriber = next((providers[r["doc_id"]] for r in rows if r["doc_id"] in providers), None)
    return out


def current_medications(meds: dict[str, MedStatus]) -> list[MedStatus]:
    return sorted((m for m in meds.values() if m.status == "active"), key=lambda m: m.drug)


# ---------------------------------------------------------------------------------------------------- reconciliation
def _state_on(meds_facts: list[dict[str, Any]], drug: str, on: str, exclude_doc: str) -> tuple[str | None, str | None]:
    """(status, strength) of a drug according to clinical documents dated on or before `on`."""
    rows = [
        f
        for f in meds_facts
        if f["value"]["drug"] == drug
        and f["doc_id"] != exclude_doc
        and f["doc_kind"] in CLINICAL_LIST_KINDS | {"discharge_summary"}
        and _date_key(f["doc_date"]) <= on
    ]
    if not rows:
        return None, None
    rows.sort(key=lambda r: (_date_key(r["doc_date"]), 2 if r["value"].get("event") == "stopped" else 1))
    last = rows[-1]
    if last["kind"] == "med_event" and last["value"].get("event") == "stopped":
        return "stopped", None
    strength = next((r["value"].get("strength") for r in reversed(rows) if r["kind"] == "medication"), None)
    return "active", strength


def reconcile(facts: list[dict[str, Any]]) -> list[Discrepancy]:
    med_facts = [f for f in facts if f["kind"] in ("medication", "med_event")]
    out: list[Discrepancy] = []
    for f in med_facts:
        if f["kind"] != "medication" or f["doc_kind"] not in ("fhir_bundle", "referral_letter"):
            continue
        drug, listed = f["value"]["drug"], f["value"].get("strength")
        status, strength = _state_on(med_facts, drug, _date_key(f["doc_date"]), f["doc_id"])
        src = "the pharmacy list" if f["doc_kind"] == "fhir_bundle" else "the referral letter"
        if status == "stopped":
            stop = next(
                (
                    g
                    for g in sorted(med_facts, key=lambda g: _date_key(g["doc_date"]), reverse=True)
                    if g["value"]["drug"] == drug and g["value"].get("event") == "stopped"
                ),
                None,
            )
            out.append(
                Discrepancy(
                    drug,
                    "listed_but_stopped",
                    f"{drug} is listed as active on {src} ({f['doc_date']}) but was stopped"
                    + (f" on {stop['doc_date']}." if stop else "."),
                    listed,
                    None,
                    [_ev(f)] + ([_ev(stop)] if stop else []),
                )
            )
        elif status == "active" and listed and strength and listed != strength:
            src_row = next(
                (
                    g
                    for g in sorted(med_facts, key=lambda g: _date_key(g["doc_date"]), reverse=True)
                    if g["value"]["drug"] == drug
                    and g["kind"] == "medication"
                    and g["doc_id"] != f["doc_id"]
                    and g["value"].get("strength") == strength
                ),
                None,
            )
            out.append(
                Discrepancy(
                    drug,
                    "different_dose",
                    f"{src.capitalize()} ({f['doc_date']}) lists {drug} {listed}, but the chart says {strength}.",
                    listed,
                    strength,
                    [_ev(f)] + ([_ev(src_row)] if src_row else []),
                )
            )
    return out


# ---------------------------------------------------------------------------------------------------- safety
def _allergy_classes(allergies: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for a in allergies:
        sub = a["value"]["substance"].lower()
        for cls, words in ALLERGY_CLASSES.items():
            if sub in words:
                out.setdefault(cls, a)
    return out


def _matches(spec: str, drug: str) -> bool:
    if spec.startswith("class:"):
        d = DRUG_BY_NAME.get(drug)
        return bool(d and d.drug_class == spec[6:])
    return spec == drug


def safety(current: list[MedStatus], allergies: list[dict[str, Any]], labs: list[dict[str, Any]]) -> list[Alert]:
    out: list[Alert] = []
    classes = _allergy_classes(allergies)
    for m in current:
        d = DRUG_BY_NAME.get(m.drug)
        if not d:
            continue
        for cls in d.allergy_classes:
            if cls in classes:
                a = classes[cls]
                out.append(
                    Alert(
                        "allergy_conflict",
                        "major",
                        [m.drug, a["value"]["substance"]],
                        f"{m.drug} belongs to the {cls} group and the patient is allergic to "
                        f"{a['value']['substance']}" + (f" ({a['value']['reaction']})." if a["value"].get("reaction") else "."),
                        "Allergy class table",
                        [*m.evidence[:1], _ev(a)],
                    )
                )
        for cls, (allergy_cls, note) in CROSS_REACTIVE.items():
            if cls in d.allergy_classes and allergy_cls in classes:
                out.append(
                    Alert(
                        "cross_reactivity",
                        "caution",
                        [m.drug, classes[allergy_cls]["value"]["substance"]],
                        note,
                        "Allergy class table",
                        [*m.evidence[:1], _ev(classes[allergy_cls])],
                    )
                )
    names = [m.drug for m in current]
    seen: set[tuple[str, str]] = set()
    for rule in INTERACTIONS:
        for first in names:
            for second in names:
                if first == second or (first, second) in seen:
                    continue
                if not (_matches(rule.a, first) and _matches(rule.b, second)):
                    continue
                if rule.a == "simvastatin" and rule.b == "amlodipine":
                    sim = next(m for m in current if m.drug == "simvastatin")
                    if sim.strength and float(sim.strength.split()[0]) <= 20:
                        continue  # the limit is 20 mg with amlodipine
                seen.update({(first, second), (second, first)})
                ev = [m.evidence[0] for m in current if m.drug in (first, second) and m.evidence]
                out.append(
                    Alert(
                        "interaction",
                        rule.severity,
                        sorted([first, second]),
                        f"{first} with {second}: {rule.effect}",
                        rule.source,
                        ev,
                    )
                )
    by_class: dict[str, list[MedStatus]] = {}
    for m in current:
        d = DRUG_BY_NAME.get(m.drug)
        if d:
            by_class.setdefault(d.drug_class, []).append(m)
    for cls, ms in by_class.items():
        if len(ms) > 1 and cls not in ("penicillin antibiotic",):
            out.append(
                Alert(
                    "duplicate_therapy",
                    "moderate",
                    sorted(m.drug for m in ms),
                    f"Two {cls}s are active: {' and '.join(sorted(m.drug for m in ms))}.",
                    "Drug class table",
                    [m.evidence[0] for m in ms if m.evidence],
                )
            )
    latest = {}
    for lab in sorted(labs, key=lambda x: _date_key(x["value"].get("date"))):
        latest[lab["value"]["name"]] = lab
    k = latest.get("potassium")
    if k and k["value"]["value"] > 5.1 and any(m.drug in ("spironolactone", "lisinopril", "losartan") for m in current):
        out.append(
            Alert(
                "lab",
                "major",
                [m.drug for m in current if m.drug in ("spironolactone", "lisinopril", "losartan")],
                f"Potassium {k['value']['value']} mmol/L is high while on a potassium-raising medicine.",
                "FDA prescribing information (spironolactone, ACE inhibitors)",
                [_ev(k)],
            )
        )
    e = latest.get("egfr")
    if e and e["value"]["value"] < 45 and any(m.drug == "metformin" for m in current):
        out.append(
            Alert(
                "lab",
                "major" if e["value"]["value"] < 30 else "moderate",
                ["metformin"],
                f"eGFR {e['value']['value']}: metformin is contraindicated below 30 and not recommended to start "
                "between 30 and 45.",
                "FDA prescribing information (metformin)",
                [_ev(e)],
            )
        )
    inr = latest.get("inr")
    if inr and inr["value"]["value"] > 3.5 and any(m.drug == "warfarin" for m in current):
        out.append(
            Alert(
                "lab",
                "major",
                ["warfarin"],
                f"INR {inr['value']['value']} is above the usual target range.",
                "FDA prescribing information (warfarin)",
                [_ev(inr)],
            )
        )
    return out


# ---------------------------------------------------------------------------------------------------- labs
def lab_series(facts: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for f in facts:
        if f["kind"] == "lab":
            out.setdefault(f["value"]["name"], []).append(f)
    for name in out:
        out[name].sort(key=lambda r: _date_key(r["value"].get("date")))
    return out


def trend(series: list[dict[str, Any]]) -> str:
    if len(series) < 2:
        return "single result"
    a, b = series[0]["value"]["value"], series[-1]["value"]["value"]
    return "up" if b > a else "down" if b < a else "flat"


def lab_range(name: str) -> str:
    lab = LAB_BY_NAME.get(name)
    if not lab:
        return ""
    if lab.low is not None and lab.high is not None:
        return f"{lab.low}-{lab.high} {lab.unit}".strip()
    return (f"below {lab.high} {lab.unit}" if lab.high is not None else f"above {lab.low} {lab.unit}").strip()
