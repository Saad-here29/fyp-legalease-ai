"""Audit-log rows for uploads, attachments, analyses and contract actions,
and GET /research/stats behind login. The model is a mock: no Groq call."""

import uuid

import pytest

from app.api.v1 import documents as documents_api
from app.core.config import settings
from app.core.security import hash_password
from app.models.audit import ActivityLog
from app.models.enums import UserRole
from app.models.user import User


def _login(client, db_session, email, role=UserRole.LAWYER):
    db_session.add(User(email=email, password_hash=hash_password("TestPass123"), full_name="User",
                        role=role, is_active=True, is_verified=True))
    db_session.commit()
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "TestPass123"})
    return {"Authorization": "Bearer " + r.json()["tokens"]["access_token"], "User-Agent": "audit-test"}


def _rows(db_session, action):
    db_session.expire_all()
    return db_session.query(ActivityLog).filter(ActivityLog.action == action).order_by(ActivityLog.created_at).all()


@pytest.fixture
def lawyer(client, db_session):
    return _login(client, db_session, "audit-lawyer@gmail.com")


@pytest.fixture
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    return tmp_path


class MockAI:
    enabled = True

    def summarise(self, text, hint="", *, focus_gaps=False):
        return "1) Summary\nA lease.\n4) Key clauses\n- Rent\n5) Risk flags\n- No notice period"

    def chat(self, history, system="", **kwargs):
        return "This NON-DISCLOSURE AGREEMENT is made between the parties. Confidentiality. Term. Governing law."


@pytest.fixture
def mock_ai(monkeypatch):
    monkeypatch.setattr(documents_api, "get_ai_client", lambda: MockAI())
    from app.services import contract_service
    monkeypatch.setattr(contract_service, "get_ai_client", lambda: MockAI())
    monkeypatch.setattr(settings, "REASONING_V2", False)


def test_upload_is_audited(client, db_session, lawyer, folder):
    r = client.post("/api/v1/documents/upload", headers=lawyer,
                    files={"file": ("lease.txt", b"The tenant shall pay rent.", "text/plain")})
    assert r.status_code == 201
    [row] = _rows(db_session, "DOCUMENT_UPLOADED")
    assert str(row.entity_id) == r.json()["id"] and row.entity_type == "document"
    assert row.new_values["file_type"] == "txt" and row.new_values["size_bytes"] == 26
    assert row.user_agent == "audit-test" and row.ip_address


def test_refused_upload_writes_no_audit_row(client, db_session, lawyer, folder):
    client.post("/api/v1/documents/upload", headers=lawyer, files={"file": ("x.pdf", b"MZ\x90", "application/pdf")})
    assert _rows(db_session, "DOCUMENT_UPLOADED") == []


def test_analysis_is_audited(client, db_session, lawyer, folder, mock_ai, monkeypatch):
    r = client.post("/api/v1/documents/upload", headers=lawyer,
                    files={"file": ("lease.txt", b"The tenant shall pay rent.", "text/plain")})
    doc_id = r.json()["id"]

    class _Session:
        def __enter__(self):
            return db_session

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(documents_api, "SessionLocal", _Session)
    monkeypatch.setattr(documents_api.ner, "extract_entities", lambda text: documents_api.ner.NerResult(available=False))
    a = client.post(f"/api/v1/documents/{doc_id}/analyze", headers=lawyer)
    assert a.status_code == 200, a.text
    [row] = _rows(db_session, "DOCUMENT_ANALYSED")
    assert row.entity_id == uuid.UUID(doc_id) and row.new_values["ner_available"] is False


def test_contract_actions_are_audited(client, db_session, lawyer, mock_ai):
    from app.ai.contract_templates import get_template
    fields = {f["key"]: "value" for f in get_template("nda")["required_fields"]}
    r = client.post("/api/v1/contracts/draft", headers=lawyer, json={"contract_type": "nda", "fields": fields})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    [drafted] = _rows(db_session, "CONTRACT_DRAFTED")
    assert drafted.entity_type == "contract" and str(drafted.entity_id) == cid

    e = client.post(f"/api/v1/contracts/{cid}/versions", headers=lawyer, json={"content": "Edited text, confidentiality."})
    assert e.status_code == 201, e.text
    [edited] = _rows(db_session, "CONTRACT_EDITED")
    assert edited.new_values == {"version_number": 2}

    c = client.post(f"/api/v1/contracts/{cid}/check-compliance", headers=lawyer, json={})
    assert c.status_code == 200, c.text
    [checked] = _rows(db_session, "CONTRACT_COMPLIANCE_CHECKED")
    assert checked.new_values["version_number"] == 2 and "all_passed" in checked.new_values


def test_case_lifecycle_is_audited(client, db_session, lawyer):
    # Created directly (no login call) — the test never needs this user's
    # own session, only their id and email for the lawyer's case actions.
    client_user = User(email="case-audit-client@gmail.com", password_hash=hash_password("TestPass123"),
                       full_name="Case Audit Client", role=UserRole.CLIENT, is_active=True, is_verified=True)
    db_session.add(client_user)
    db_session.commit()
    client_id = client_user.id

    r = client.post("/api/v1/cases", headers=lawyer, json={"title": "Audit case", "case_type": "divorce"})
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    [created] = _rows(db_session, "CASE_CREATED")
    assert str(created.entity_id) == cid and created.new_values["title"] == "Audit case"

    a = client.post(f"/api/v1/cases/{cid}/assign-client", headers=lawyer, json={"client_email": "case-audit-client@gmail.com"})
    assert a.status_code == 200, a.text
    [assigned] = _rows(db_session, "CASE_CLIENT_ASSIGNED")
    assert assigned.new_values["client_id"] == str(client_id)

    d = client.patch(f"/api/v1/cases/{cid}", headers=lawyer, json={"next_hearing_date": "2027-02-01"})
    assert d.status_code == 200, d.text
    [hearing] = _rows(db_session, "CASE_HEARING_SET")
    assert hearing.new_values["next_hearing_date"] == "2027-02-01"

    s = client.patch(f"/api/v1/cases/{cid}/status", headers=lawyer, json={"status": "in_progress"})
    assert s.status_code == 200, s.text
    status_rows = _rows(db_session, "CASE_STATUS_CHANGED")  # 2nd row: assigning the client auto-moved CREATED->ASSIGNED
    status = status_rows[-1]
    assert status.old_values["status"] == "assigned" and status.new_values["status"] == "in_progress"

    n = client.post(f"/api/v1/cases/{cid}/research", headers=lawyer,
                    json={"title": "s. 10", "citation": "Act, 1961", "excerpt": "...", "source_id": "doc/s10"})
    assert n.status_code == 201, n.text
    [saved] = _rows(db_session, "RESEARCH_SAVED_TO_CASE")
    assert saved.new_values["title"] == "s. 10"


def test_research_stats_needs_login(client, db_session, monkeypatch):
    from app.api.v1 import research as research_router
    monkeypatch.setattr(research_router.embeddings, "index_stats", lambda: {"chunks": 1, "documents": 1})
    r = client.get("/api/v1/research/stats")
    assert r.status_code == 401
    h = _login(client, db_session, "stats@gmail.com", UserRole.STUDENT)
    assert client.get("/api/v1/research/stats", headers=h).status_code == 200
