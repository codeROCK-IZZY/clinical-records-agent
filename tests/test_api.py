import pytest
from fastapi.testclient import TestClient

from chartwise.api import create_app


@pytest.fixture()
def client(store, tmp_path):
    return TestClient(create_app(store, model=None, static_dir=tmp_path))


def login(c, user="dr.raman"):
    r = c.post("/api/auth/login", json={"username": user, "password": "chartwise-demo"}, headers={"X-Chartwise": "1"})
    assert r.status_code == 200, r.text
    return c


def test_login_and_csrf_header(client):
    assert client.post("/api/auth/login", json={"username": "dr.raman", "password": "chartwise-demo"}).status_code == 403
    assert (
        client.post(
            "/api/auth/login", json={"username": "dr.raman", "password": "nope"}, headers={"X-Chartwise": "1"}
        ).status_code
        == 401
    )
    login(client)
    assert client.get("/api/me").json()["role"] == "clinician"
    assert client.get("/api/me").headers["content-security-policy"].startswith("default-src 'self'")


def test_patient_list_and_isolation(client):
    login(client)
    ids = {p["id"] for p in client.get("/api/patients").json()}
    assert ids == {"P001", "P002"}
    assert client.get("/api/patients/P013").status_code == 404  # someone else's patient
    assert client.get("/api/patients/NOPE").status_code == 404  # unknown: same answer
    assert client.get("/api/documents/P013-D01").status_code == 404
    rec = client.get("/api/patients/P001").json()
    assert rec["patient"]["id"] == "P001" and rec["medications"]


def test_patient_portal_sees_only_own_record(client):
    login(client, "patient.p001")
    assert [p["id"] for p in client.get("/api/patients").json()] == ["P001"]
    assert client.get("/api/patients/P002").status_code == 404
    assert client.get("/api/patients/P001/fhir").status_code == 404  # patients can't use clinician export


def test_chat_and_encrypted_history(client, store):
    login(client)
    r = client.post(
        "/api/chat", json={"message": "What allergies are recorded?", "patient_id": "P001"}, headers={"X-Chartwise": "1"}
    ).json()
    assert r["citations"] and r["patient_id"] == "P001"
    raw = store.db.execute("SELECT body FROM messages WHERE chat_id = ? LIMIT 1", (r["chat_id"],)).fetchone()["body"]
    assert "allergies" not in raw  # stored encrypted
    hist = client.get(f"/api/chats/{r['chat_id']}").json()
    assert hist[0]["text"] == "What allergies are recorded?"


def test_upload_naming_another_patient_goes_to_review(client):
    login(client)
    other = (
        b"Northgate Primary Care\nPatient: Someone Else    DOB: January 1, 1990    MRN: 21827863\nDate of visit: May 1, 2025\n"
    )
    r = client.post(
        "/api/documents",
        files={"file": ("note.txt", other, "text/plain")},
        data={"patient_id": "P001"},
        headers={"X-Chartwise": "1"},
    ).json()
    assert r["status"] == "identity_conflict"  # MRN 21827863 belongs to P002, not P001


def test_fhir_export(client):
    login(client)
    b = client.get("/api/patients/P001/fhir").json()
    kinds = {e["resource"]["resourceType"] for e in b["entry"]}
    assert {"Patient", "MedicationStatement", "Condition", "Provenance", "DocumentReference"} <= kinds
