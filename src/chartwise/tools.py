"""Record tools: what the agent (and the MCP server) can ask about one patient. Every result carries the evidence
(document, page, quote) it was built from. Callers must have checked access for `patient_id` first."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from . import record
from .record import Evidence, MedStatus
from .search import search
from .store import Store


def _ev(row: dict[str, Any]) -> Evidence:
    return Evidence(
        row["doc_id"], row["doc_kind"], row["doc_date"], row["page"], row["quote"], row.get("start", 0), row.get("end", 0)
    )


def medications(store: Store, pid: str) -> dict[str, MedStatus]:
    providers = {
        r["doc_id"]: r["value"]["name"]
        for r in store.facts(pid, ("prescriber",))
        if r["value"].get("role") in ("provider", "attending")
    }
    return record.medications(store.facts(pid, ("medication", "med_event")), providers)


def current_medications(store: Store, pid: str) -> list[MedStatus]:
    return record.current_medications(medications(store, pid))


def allergies(store: Store, pid: str) -> tuple[list[dict[str, Any]], list[Evidence]]:
    """Unique allergies (latest document wins for the reaction) and, when there are none, the 'no known allergies'
    statements as evidence."""
    rows = sorted(store.facts(pid, ("allergy",)), key=lambda r: r["doc_date"] or "")
    uniq: dict[str, dict[str, Any]] = {}
    for r in rows:
        uniq[r["value"]["substance"]] = r
    nka: list[Evidence] = []
    if not uniq:
        for d in store.documents(pid):
            if d["kind"] in ("progress_note", "discharge_summary", "referral_letter"):
                for p in (store.document(d["id"]) or {}).get("pages", []):
                    low = p["text"].lower()
                    for phrase in ("no known drug allergies", "nkda"):
                        i = low.find(phrase)
                        if i >= 0:
                            nka.append(
                                Evidence(
                                    d["id"],
                                    d["kind"],
                                    d["date"],
                                    p["number"],
                                    p["text"][max(0, i - 12) : i + len(phrase)].strip(),
                                    i,
                                    i + len(phrase),
                                )
                            )
                            break
    return list(uniq.values()), nka[:2]


def labs(store: Store, pid: str) -> dict[str, list[dict[str, Any]]]:
    return record.lab_series(store.facts(pid, ("lab",)))


def admissions(store: Store, pid: str) -> list[dict[str, Any]]:
    return sorted(store.facts(pid, ("admission",)), key=lambda r: r["doc_date"] or "")


def imaging(store: Store, pid: str) -> list[dict[str, Any]]:
    return sorted(store.facts(pid, ("imaging",)), key=lambda r: r["doc_date"] or "")


def conditions(store: Store, pid: str) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for r in sorted(store.facts(pid, ("condition",)), key=lambda r: r["doc_date"] or ""):
        seen.setdefault(r["value"]["name"], r)
    return list(seen.values())


def safety(store: Store, pid: str) -> list[record.Alert]:
    al, _ = allergies(store, pid)
    return record.safety(current_medications(store, pid), al, store.facts(pid, ("lab",)))


def reconcile(store: Store, pid: str) -> list[record.Discrepancy]:
    return record.reconcile(store.facts(pid, ("medication", "med_event")))


def documents(store: Store, pid: str) -> list[dict[str, Any]]:
    return store.documents(pid)


def find(store: Store, pid: str, query: str, k: int = 5) -> tuple[list[Any], str]:
    return search(store, pid, query, k)


def summary(store: Store, pid: str) -> dict[str, Any]:
    """A one-screen overview: problems, current medicines, allergies, latest results, admissions, open alerts."""
    al, nka = allergies(store, pid)
    series = labs(store, pid)
    return {
        "patient": store.patient(pid),
        "conditions": [r["value"] for r in conditions(store, pid)],
        "medications": [asdict(m) | {"evidence": [e.cite() for e in m.evidence]} for m in current_medications(store, pid)],
        "allergies": [r["value"] for r in al],
        "no_known_allergies": bool(nka),
        "labs": {
            n: {
                "latest": s[-1]["value"],
                "trend": record.trend(s),
                "range": record.lab_range(n),
                "series": [{"date": r["value"].get("date"), "value": r["value"]["value"]} for r in s],
            }
            for n, s in series.items()
        },
        "admissions": [r["value"] | {"doc_id": r["doc_id"]} for r in admissions(store, pid)],
        "alerts": [asdict(a) | {"evidence": [e.cite() for e in a.evidence]} for a in safety(store, pid)],
        "discrepancies": [asdict(d) | {"evidence": [e.cite() for e in d.evidence]} for d in reconcile(store, pid)],
        "documents": documents(store, pid),
    }
