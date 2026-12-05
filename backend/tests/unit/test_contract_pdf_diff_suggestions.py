"""Contract Drafting gaps closed in this phase: PDF export, a line-by-line
version diff, and model-suggested missing clauses. The model is mocked —
no Groq call in these tests."""

import io

import fitz
import pytest

from app.core.exceptions import NotAuthorized
from app.core.security import create_access_token, hash_password
from app.models.case import Case
from app.models.contract import Contract, ContractVersion
from app.models.enums import CaseStatus, CaseType, ContractType, UserRole
from app.models.user import User
from app.services import contract_service
from app.services.contract_service import ContractService

FULL = ("This Agreement protects all Confidential Information.\n"
        "The term of this agreement is three years.\n"
        "It is governed by the laws of Pakistan.\n"
        "The parties may seek injunctive relief.")
NO_CONFIDENTIALITY = ("The term of this agreement is three years.\n"
                      "It is governed by the laws of Pakistan.\n"
                      "The parties may seek injunctive relief.")


def _user(db, email, role):
    u = User(email=email, password_hash=hash_password("x"), full_name=email.split("@")[0], role=role,
             is_active=True, is_verified=True)
    db.add(u)
    db.flush()
    return u


@pytest.fixture
def setup(db_session):
    people = {r: _user(db_session, f"{r}@gmail.com", role) for r, role in [
        ("drafter", UserRole.LAWYER), ("other", UserRole.LAWYER), ("client", UserRole.CLIENT)]}
    case = Case(title="Supply dispute", case_type=CaseType.COMMERCIAL, status=CaseStatus.ASSIGNED,
                assigned_lawyer_id=people["drafter"].id, client_id=people["client"].id)
    db_session.add(case)
    db_session.flush()
    c = Contract(created_by_id=people["drafter"].id, case_id=case.id, contract_type=ContractType.NDA,
                 title="NDA", fields={})
    db_session.add(c)
    db_session.flush()
    db_session.add(ContractVersion(contract_id=c.id, version_number=1, content=NO_CONFIDENTIALITY))
    db_session.add(ContractVersion(contract_id=c.id, version_number=2, content=FULL))
    db_session.commit()
    return people, c


# ------------------------------------------------------------------ PDF export

def test_pdf_export_has_the_title_and_the_version_text(db_session, setup):
    people, c = setup
    pdf_bytes = ContractService(db_session).export_pdf(c.id, people["drafter"])  # defaults to latest (v2)
    assert pdf_bytes[:4] == b"%PDF"
    doc = fitz.open(stream=io.BytesIO(pdf_bytes), filetype="pdf")
    text = "\n".join(p.get_text() for p in doc)
    doc.close()
    assert "NDA" in text and "Version 2" in text
    assert "injunctive relief" in text


def test_pdf_export_can_target_an_older_version(db_session, setup):
    people, c = setup
    pdf_bytes = ContractService(db_session).export_pdf(c.id, people["client"], version_number=1)
    doc = fitz.open(stream=io.BytesIO(pdf_bytes), filetype="pdf")
    text = "\n".join(p.get_text() for p in doc)
    doc.close()
    assert "Version 1" in text and "Confidential Information" not in text


def test_pdf_export_over_http(client, db_session, setup):
    people, c = setup
    tok = create_access_token(people["drafter"].id, "lawyer", people["drafter"].token_version)
    r = client.get(f"/api/v1/contracts/{c.id}/pdf", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert r.content[:4] == b"%PDF"


def test_pdf_export_denies_a_stranger(db_session, setup):
    people, c = setup
    with pytest.raises(NotAuthorized):
        ContractService(db_session).export_pdf(c.id, people["other"])


# ------------------------------------------------------------------ version diff

def test_diff_shows_the_added_confidentiality_clause(db_session, setup):
    people, c = setup
    d = ContractService(db_session).diff_versions(c.id, people["client"], 1, 2)
    assert d["from_version"] == 1 and d["to_version"] == 2
    added = [line["text"] for line in d["lines"] if line["op"] == "added"]
    assert any("Confidential Information" in t for t in added)
    assert any(line["op"] == "unchanged" for line in d["lines"])


def test_diff_over_http(client, db_session, setup):
    people, c = setup
    tok = create_access_token(people["drafter"].id, "lawyer", people["drafter"].token_version)
    r = client.get(f"/api/v1/contracts/{c.id}/diff?from_version=1&to_version=2",
                   headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.text
    assert any(line["op"] == "added" for line in r.json()["lines"])


# ------------------------------------------------------------------ clause suggestions

class MockAI:
    enabled = True
    calls = 0

    def chat(self, history, system="", **kwargs):
        MockAI.calls += 1
        return (
            '[{"name": "Confidentiality clause", '
            '"suggested_text": "The Receiving Party shall keep all Confidential Information secret."}]'
        )


@pytest.fixture
def mock_ai(monkeypatch):
    MockAI.calls = 0
    monkeypatch.setattr(contract_service, "get_ai_client", lambda: MockAI())


def test_suggests_the_missing_clause(db_session, setup, mock_ai):
    people, c = setup
    result = ContractService(db_session).suggest_clauses(c.id, people["drafter"], version_number=1)
    assert MockAI.calls == 1
    [s] = result["suggestions"]
    assert s["name"] == "Confidentiality clause" and "secret" in s["suggested_text"]


def test_no_model_call_when_nothing_is_missing(db_session, setup, mock_ai):
    people, c = setup
    result = ContractService(db_session).suggest_clauses(c.id, people["drafter"], version_number=2)
    assert MockAI.calls == 0
    assert result["suggestions"] == []


def test_falls_back_gracefully_on_bad_json(db_session, setup, monkeypatch):
    class BadAI:
        enabled = True

        def chat(self, history, system="", **kwargs):
            return "not json at all"

    monkeypatch.setattr(contract_service, "get_ai_client", lambda: BadAI())
    people, c = setup
    result = ContractService(db_session).suggest_clauses(c.id, people["drafter"], version_number=1)
    [s] = result["suggestions"]
    assert s["name"] == "Confidentiality clause" and s["suggested_text"]


def test_suggest_clauses_over_http(client, db_session, setup, mock_ai):
    people, c = setup
    tok = create_access_token(people["drafter"].id, "lawyer", people["drafter"].token_version)
    r = client.post(f"/api/v1/contracts/{c.id}/suggest-clauses", json={"version_number": 1},
                    headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 200, r.text
    assert r.json()["suggestions"][0]["name"] == "Confidentiality clause"
