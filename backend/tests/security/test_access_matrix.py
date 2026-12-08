"""Role access matrix: every API route called with no login, as a lawyer, a client and a student who do
NOT own the data, and as the owner (a control, so a route that refuses everyone is not mistaken for a
safe one). User A owns a case, a document, a chat, a contract, a simulator session and a notification;
user B (another lawyer, an unlinked client, another student) asks for them by id.

Expected: no login 401; a role the route is not for 403; someone else's object 403 or 404; and no
response to a non-owner ever contains one of A's ids. All outside calls are fakes (tests/security/fakes.py).

ACCESS_MATRIX_OUT=<file> writes the table (route, role, expected, actual) as markdown."""

from __future__ import annotations

import io
import os
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1 import documents as documents_api
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.client import Client
from app.models.contract import Contract, ContractVersion
from app.models.enums import ContractType, UserRole
from app.models.lawyer import Lawyer
from app.models.notification import Notification
from app.models.student import Student
from app.models.user import User
from app.simulator import models as _sim_models  # noqa: F401  (registers the simulator tables)
from app.simulator.db import SimBase, get_sim_db
from tests.security import fakes

DENY = {403, 404}
ANON = {401}
ROLES = ("anon", "owner", "lawyer", "client", "student")
PROFILE = {UserRole.LAWYER: Lawyer, UserRole.CLIENT: Client, UserRole.STUDENT: Student}


@pytest.fixture
def sim_db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SimBase.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    app.dependency_overrides[get_sim_db] = lambda: s
    yield s
    s.close()
    eng.dispose()


def _user(db, email, role):
    u = User(email=email, password_hash=hash_password("Matrix#Pass1"), full_name=email.split("@")[0], role=role,
             is_active=True, is_verified=True)
    db.add(u)
    db.flush()
    db.add(PROFILE[role](user_id=u.id))
    db.commit()
    return SimpleNamespace(id=u.id, email=email,
                           hdr={"Authorization": f"Bearer {create_access_token(u.id, role.value, u.token_version)}"})


def _call(client, method, path, who, **kw):
    client.cookies.clear()                 # a cookie from an earlier call must not sign this one in
    limiter.reset()                        # the matrix makes many calls; rate limits are tested elsewhere
    headers = who.hdr if who is not None else {}
    return client.request(method, path, headers=headers, **kw)


def _ok(code):
    return 200 <= code < 300


def _fmt(expected):
    if expected == "2xx":
        return "2xx"
    return "/".join(str(c) for c in sorted(expected))


@pytest.fixture
def world(client, db_session, sim_db, engine, monkeypatch, tmp_path):
    fakes.install(monkeypatch)
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    # analyze_document opens its own SessionLocal() instead of using the get_db override
    # (by design: no session held open across the LLM call) — point it at the same test
    # database, same pattern as tests/unit/test_analyze_no_text.py.
    monkeypatch.setattr(documents_api, "SessionLocal", sessionmaker(bind=engine))
    w = SimpleNamespace()
    w.lawyer_a = _user(db_session, "matrix.lawyer.a@gmail.com", UserRole.LAWYER)
    w.client_a = _user(db_session, "matrix.client.a@gmail.com", UserRole.CLIENT)
    w.student_a = _user(db_session, "matrix.student.a@gmail.com", UserRole.STUDENT)
    w.lawyer_b = _user(db_session, "matrix.lawyer.b@gmail.com", UserRole.LAWYER)
    w.client_b = _user(db_session, "matrix.client.b@gmail.com", UserRole.CLIENT)
    w.student_b = _user(db_session, "matrix.student.b@gmail.com", UserRole.STUDENT)

    r = _call(client, "POST", "/api/v1/cases", w.lawyer_a,
              json={"title": "Matrix custody case", "case_type": "custody", "client_email": w.client_a.email})
    assert r.status_code == 201, r.text
    w.case = r.json()["id"]
    r = _call(client, "POST", "/api/v1/documents/upload", w.lawyer_a, data={"case_id": w.case},
              files={"file": ("lease.txt", b"The tenant shall pay rent of 50,000 rupees each month.", "text/plain")})
    assert r.status_code == 201, r.text
    w.doc = r.json()["id"]
    r = _call(client, "POST", "/api/v1/chat/message", w.lawyer_a, json={"message": "What is khula in Pakistan?"})
    assert r.status_code == 200, r.text
    w.chat = r.json()["session_id"]
    c = Contract(created_by_id=uuid.UUID(str(w.lawyer_a.id)), case_id=uuid.UUID(w.case), contract_type=ContractType.NDA,
                 title="Matrix NDA", fields={"disclosing_party": "A"})
    db_session.add(c)
    db_session.flush()
    for n in (1, 2):
        db_session.add(ContractVersion(contract_id=c.id, version_number=n,
                                       content=f"Non-disclosure agreement, version {n}. Both parties keep secrets."))
    db_session.commit()
    w.contract = str(c.id)
    r = _call(client, "POST", "/api/v1/simulator/hearings/sessions", w.student_a,
              json={"hearing_id": "custody_hamza", "side": "a"})
    assert r.status_code == 201, r.text
    w.sim = r.json()["id"]
    w.notif = str(db_session.query(Notification).filter(Notification.user_id == w.client_a.id).first().id)
    w.secrets = [w.case, w.doc, w.chat, w.contract, w.sim, w.notif]
    return w


def _rows(w):
    """(method, path, request kwargs, owner, {role: expected}). Expected is a set of codes or "2xx"."""
    any_user = {"lawyer": "2xx", "client": "2xx", "student": "2xx"}
    not_client = {"lawyer": "2xx", "client": {403}, "student": "2xx"}
    lawyer_only = {"lawyer": "2xx", "client": {403}, "student": {403}}
    others = {"lawyer": DENY, "client": DENY, "student": DENY}
    L, S, C = w.lawyer_a, w.student_a, w.client_a
    case, doc, chat, con, sim = w.case, w.doc, w.chat, w.contract, w.sim
    txt = {"files": {"file": ("note.txt", b"A short note about the hearing.", "text/plain")}}
    audio = {"files": {"file": ("a.webm", b"\x1aE\xdf\xa3" + b"0" * 64, "audio/webm")}, "data": {"language": "en"}}
    return [
        ("GET", "/api/v1/auth/me", {}, L, "2xx", any_user),
        ("GET", "/api/v1/cases", {}, L, "2xx", any_user),
        ("GET", "/api/v1/cases/stats", {}, L, "2xx", any_user),
        ("POST", "/api/v1/cases", {"json": {"title": "Another case", "case_type": "civil"}}, L, "2xx", lawyer_only),
        ("GET", f"/api/v1/cases/{case}", {}, L, "2xx", others),
        ("GET", f"/api/v1/cases/{case}/timeline", {}, L, "2xx", others),
        ("GET", f"/api/v1/cases/{case}/documents", {}, L, "2xx", others),
        # client_a is already linked (at case creation), so the owner gets 409 already_exists.
        ("POST", f"/api/v1/cases/{case}/assign-client", {"json": {"client_email": w.client_a.email}}, L, {409}, others),
        ("PATCH", f"/api/v1/cases/{case}", {"json": {"description": "Changed by the matrix test."}}, L, "2xx", others),
        ("PATCH", f"/api/v1/cases/{case}/status", {"json": {"status": "in_progress"}}, L, "2xx", others),
        ("POST", f"/api/v1/cases/{case}/research", {"json": {"title": "Saved note"}}, L, "2xx", others),
        ("GET", "/api/v1/chat/options", {}, L, "2xx", any_user),
        ("GET", "/api/v1/chat/sessions", {}, L, "2xx", any_user),
        ("GET", f"/api/v1/chat/sessions/{chat}/history", {}, L, "2xx", others),
        ("POST", "/api/v1/chat/message", {"json": {"message": "Continue please.", "session_id": chat}}, L, "2xx", others),
        ("POST", "/api/v1/chat/message", {"json": {"message": "About this case?", "case_id": case}}, L, "2xx", others),
        ("GET", "/api/v1/research/stats", {}, L, "2xx", any_user),
        ("POST", "/api/v1/research/search", {"json": {"query": "custody of a minor"}}, L, "2xx", any_user),
        ("POST", "/api/v1/research/analyze", {"json": {"text": "Section 7 of the Guardians and Wards Act."}}, L, "2xx", any_user),
        ("GET", "/api/v1/documents/capabilities", {}, L, "2xx", any_user),
        ("POST", "/api/v1/documents/upload", txt, L, "2xx", any_user),
        ("POST", "/api/v1/documents/upload", {**txt, "data": {"case_id": case}}, L, "2xx", others),
        ("GET", f"/api/v1/documents/{doc}", {}, L, "2xx", others),
        ("POST", f"/api/v1/documents/{doc}/attach", {"json": {"case_id": case}}, L, "2xx", others),
        ("POST", f"/api/v1/documents/{doc}/analyze", {}, L, "2xx", others),
        ("GET", "/api/v1/kb/stats", {}, L, "2xx", any_user),
        ("GET", "/api/v1/kb/documents", {}, L, "2xx", any_user),
        ("GET", "/api/v1/kb/updates", {}, L, {200, 404}, {r: {200, 404} for r in any_user}),
        ("GET", "/api/v1/kb/documents/no-such-law", {}, L, {404}, {r: {404} for r in any_user}),
        ("GET", "/api/v1/kb/judgments", {}, L, {200, 404}, {r: {200, 404} for r in any_user}),
        ("GET", "/api/v1/contracts", {}, L, "2xx", any_user),
        ("POST", "/api/v1/contracts/draft", {"json": {"contract_type": "nda", "fields": {}}}, L, {201, 422, 503}, {"lawyer": {201, 422, 503}, "client": {403}, "student": {403}}),
        ("GET", f"/api/v1/contracts/{con}", {}, L, "2xx", others),
        ("GET", f"/api/v1/contracts/{con}/versions", {}, L, "2xx", others),
        ("POST", f"/api/v1/contracts/{con}/versions", {"json": {"content": "Edited agreement text, long enough to save."}}, L, "2xx", others),
        ("POST", f"/api/v1/contracts/{con}/check-compliance", {}, L, "2xx", others),
        ("GET", f"/api/v1/contracts/{con}/pdf", {}, L, "2xx", others),
        ("GET", f"/api/v1/contracts/{con}/diff?from_version=1&to_version=2", {}, L, "2xx", others),
        ("POST", f"/api/v1/contracts/{con}/suggest-clauses", {}, L, {200, 422, 503}, others),
        ("GET", "/api/v1/notifications", {}, C, "2xx", any_user),
        ("GET", "/api/v1/notifications/unread-count", {}, C, "2xx", any_user),
        ("POST", f"/api/v1/notifications/{w.notif}/read", {}, C, "2xx", others),
        ("POST", "/api/v1/notifications/read-all", {}, C, "2xx", any_user),
        ("GET", "/api/v1/simulator/scenarios", {}, S, "2xx", not_client),
        ("GET", "/api/v1/simulator/cases", {}, S, "2xx", not_client),
        ("POST", "/api/v1/simulator/sessions", {"json": {"scenario_id": "fam-custody-xexam"}}, S, "2xx", not_client),
        ("POST", "/api/v1/simulator/hearings/sessions", {"json": {"hearing_id": "custody_hamza", "side": "b"}}, S, "2xx", not_client),
        ("GET", "/api/v1/simulator/sessions", {}, S, "2xx", not_client),
        ("GET", f"/api/v1/simulator/sessions/{sim}", {}, S, "2xx", others),
        ("PATCH", f"/api/v1/simulator/sessions/{sim}/language", {"json": {"language": "en"}}, S, "2xx", others),
        ("POST", f"/api/v1/simulator/sessions/{sim}/turns", {"json": {"text": "My client has raised the child."}}, S, "2xx", others),
        ("POST", f"/api/v1/simulator/sessions/{sim}/hint", {}, S, "2xx", others),
        ("POST", f"/api/v1/simulator/sessions/{sim}/stage", {"json": {"stage": "final_arguments"}}, S, "2xx", others),
        ("POST", f"/api/v1/simulator/sessions/{sim}/end", {}, S, {200, 422, 502, 503}, others),
        ("GET", f"/api/v1/simulator/sessions/{sim}/report", {}, S, {200, 422, 502, 503}, others),
        ("POST", "/api/v1/simulator/tts", {"json": {"text": "Order, order.", "role": "judge"}}, S, "2xx", not_client),
        ("POST", "/api/v1/simulator/transcribe", audio, S, "2xx", not_client),
        ("GET", "/api/v1/simulator/progress", {}, S, "2xx", not_client),
        ("GET", f"/api/v1/simulator/students/{w.student_a.id}/progress", {}, S, "2xx", {"lawyer": {403}, "client": {403}, "student": {403}}),
        ("GET", f"/api/v1/students/{w.student_a.id}/progress", {}, S, "2xx", {"lawyer": {403}, "client": {403}, "student": {403}}),
        ("POST", "/api/v1/simulator/case-briefs", {"json": {"case_id": case}}, L, {200, 201, 422, 502, 503}, {"lawyer": {404}, "client": {403}, "student": {403}}),
        ("GET", f"/api/v1/simulator/case-briefs/{case}", {}, L, {200, 404}, {"lawyer": {404}, "client": {403}, "student": {403}}),
        ("POST", f"/api/v1/simulator/case-briefs/{case}/start", {"json": {}}, L, {201, 404}, {"lawyer": {404}, "client": {403}, "student": {403}}),
        ("POST", "/api/v1/auth/logout", {}, L, "2xx", any_user),       # last: it revokes the caller's tokens
    ]


def test_every_route_refuses_strangers_and_never_returns_their_data(client, world):
    w = world
    actors = {"lawyer": w.lawyer_b, "client": w.client_b, "student": w.student_b}
    table, failures = [], []
    for method, path, kw, owner, owner_expected, expected in _rows(w):
        shown = path
        for key, val in (("{case}", w.case), ("{doc}", w.doc), ("{chat}", w.chat), ("{contract}", w.contract),
                         ("{sim}", w.sim), ("{notif}", w.notif), ("{student}", str(w.student_a.id))):
            shown = shown.replace(str(val), key)
        if "data" in kw and "case_id" in kw.get("data", {}):
            shown += " (case_id={case})"
        if "json" in kw and "case_id" in kw["json"]:
            shown += " (case_id={case})"
        if "json" in kw and "session_id" in kw["json"]:
            shown += " (session_id={chat})"
        plan = [("anon", None, ANON)] + [(r, actors[r], expected[r]) for r in ("lawyer", "client", "student")]
        if method == "POST" and path.endswith("/logout"):
            plan = plan + [("owner", owner, owner_expected)]
        else:
            plan = [plan[0], ("owner", owner, owner_expected)] + plan[1:]
        for role, who, exp in plan:
            r = _call(client, method, path, who, **kw)
            code = r.status_code
            good = _ok(code) if exp == "2xx" else code in exp
            leaked = role != "owner" and _ok(code) and any(s in r.text for s in w.secrets)
            if leaked:
                good = False
            table.append((method, shown, role, _fmt(exp), str(code) + (" LEAK" if leaked else ""), good))
            if not good:
                failures.append(f"{method} {shown} as {role}: expected {_fmt(exp)}, got {code}"
                                + (" and A's data in the body" if leaked else "") + f" — {r.text[:160]}")
    out = os.environ.get("ACCESS_MATRIX_OUT")
    if out:
        with io.open(out, "w", encoding="utf-8") as f:
            f.write("| Route | Role | Expected | Actual | Result |\n|---|---|---|---|---|\n")
            for method, shown, role, exp, act, good in table:
                f.write(f"| `{method} {shown}` | {role} | {exp} | {act} | {'pass' if good else 'FAIL'} |\n")
    assert not failures, "\n".join(failures)
