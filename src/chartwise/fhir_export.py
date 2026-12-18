"""Export one patient's extracted record as a FHIR R4 Bundle, with Provenance linking every resource to the
document (and quote) it was read from. Conditions carry ICD-10-CM codes; medicines and labs carry text codes only
(this demo has no RxNorm / LOINC licence data, see docs/known-limitations.md)."""

from __future__ import annotations

from typing import Any

from . import tools
from .store import Store, now


def _prov(target: str, ev: dict[str, Any]) -> dict[str, Any]:
    return {
        "resource": {
            "resourceType": "Provenance",
            "target": [{"reference": target}],
            "recorded": now(),
            "agent": [{"who": {"display": "Chartwise extraction"}}],
            "entity": [
                {"role": "source", "what": {"reference": f"DocumentReference/{ev['doc_id']}", "display": ev["quote"][:200]}}
            ],
        }
    }


def bundle(store: Store, pid: str) -> dict[str, Any]:
    p = store.patient(pid) or {}
    entries: list[dict[str, Any]] = [
        {
            "resource": {
                "resourceType": "Patient",
                "id": pid,
                "identifier": [{"system": "urn:chartwise:mrn", "value": p.get("mrn")}],
                "name": [{"text": p.get("name")}],
                "birthDate": p.get("dob"),
                "gender": p.get("sex"),
            }
        }
    ]
    for d in store.documents(pid):
        entries.append(
            {
                "resource": {
                    "resourceType": "DocumentReference",
                    "id": d["id"],
                    "status": "current",
                    "type": {"text": d["kind"].replace("_", " ")},
                    "date": d["date"],
                    "subject": {"reference": f"Patient/{pid}"},
                    "content": [{"attachment": {"title": d["filename"]}}],
                }
            }
        )
    for i, m in enumerate(tools.medications(store, pid).values(), 1):
        rid = f"med-{i}"
        entries.append(
            {
                "resource": {
                    "resourceType": "MedicationStatement",
                    "id": rid,
                    "status": "active" if m.status == "active" else "stopped",
                    "medicationCodeableConcept": {"text": f"{m.drug} {m.strength or ''}".strip()},
                    "subject": {"reference": f"Patient/{pid}"},
                    "dosage": [{"text": " ".join(x for x in (m.dose, m.route, m.frequency) if x), "asNeededBoolean": m.prn}],
                }
            }
        )
        if m.evidence:
            entries.append(_prov(f"MedicationStatement/{rid}", m.evidence[0].cite()))
    al, _ = tools.allergies(store, pid)
    for i, a in enumerate(al, 1):
        rid = f"allergy-{i}"
        res: dict[str, Any] = {
            "resourceType": "AllergyIntolerance",
            "id": rid,
            "code": {"text": a["value"]["substance"]},
            "patient": {"reference": f"Patient/{pid}"},
        }
        if a["value"].get("reaction"):
            res["reaction"] = [{"manifestation": [{"text": a["value"]["reaction"]}]}]
        entries += [{"resource": res}, _prov(f"AllergyIntolerance/{rid}", a | {"quote": a["quote"]})]
    for i, c in enumerate(tools.conditions(store, pid), 1):
        rid = f"condition-{i}"
        entries += [
            {
                "resource": {
                    "resourceType": "Condition",
                    "id": rid,
                    "subject": {"reference": f"Patient/{pid}"},
                    "code": {
                        "coding": [
                            {
                                "system": "http://hl7.org/fhir/sid/icd-10-cm",
                                "code": c["value"]["icd10"],
                                "display": c["value"]["name"],
                            }
                        ],
                        "text": c["value"]["name"],
                    },
                }
            },
            _prov(f"Condition/{rid}", c),
        ]
    n = 0
    for name, series in tools.labs(store, pid).items():
        for r in series:
            n += 1
            rid = f"lab-{n}"
            v = r["value"]
            obs: dict[str, Any] = {
                "resourceType": "Observation",
                "id": rid,
                "status": "final",
                "category": [
                    {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}
                ],
                "code": {"text": name},
                "subject": {"reference": f"Patient/{pid}"},
                "effectiveDateTime": v.get("date"),
                "valueQuantity": {"value": v["value"], "unit": v["unit"]},
            }
            if v.get("flag"):
                obs["interpretation"] = [
                    {
                        "coding": [
                            {"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation", "code": v["flag"]}
                        ]
                    }
                ]
            entries += [{"resource": obs}, _prov(f"Observation/{rid}", r)]
    return {"resourceType": "Bundle", "type": "collection", "timestamp": now(), "entry": entries}
