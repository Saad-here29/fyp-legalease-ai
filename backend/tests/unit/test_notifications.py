"""Notifications (Phase 4B): events, the API, the daily hearing-reminder job and email.
Mail is a mock: nothing is sent. No model is called."""

import uuid
from datetime import UTC, date, datetime, time, timedelta

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import StaticPool

from app.core.security import create_access_token, hash_password
from app.jobs import hearing_reminders
from app.models.case import Case
from app.models.enums import CaseStatus, CaseType, UserRole
from app.models.notification import Notification
from app.models.user import User
from app.services import notification_service
from app.services.notification_service import NotificationService
from app.utils import email as mail


def _login(client, db, email, role):
    """A bearer header for a new user (no login call, so no cookie is left on the shared client)."""
    u = User(email=email, password_hash=hash_password("TestPass123"), full_name=email.split("@")[0],
             role=role, is_active=True, is_verified=True)
    db.add(u)
    db.commit()
    db.refresh(u)
    return {"Authorization": f"Bearer {create_access_token(u.id, u.role.value, u.token_version)}"}


def _uid(db, email):
    return db.query(User).filter(User.email == email).one().id


def _mine(db, email, kind=None):
    db.expire_all()
    q = db.query(Notification).filter(Notification.user_id == _uid(db, email))
    if kind:
        q = q.filter(Notification.kind == kind)
    return q.all()


@pytest.fixture
def sent(monkeypatch):
    """Records every email instead of sending it. SMTP counts as configured unless a test says not."""
    out = []
    monkeypatch.setattr(notification_service, "send_email", lambda to, subject, html, text: out.append((to, subject, text)))
    monkeypatch.setattr(mail, "_smtp_configured", lambda: True)
    return out


@pytest.fixture
def people(client, db_session):
    return {
        "lawyer": _login(client, db_session, "n-lawyer@gmail.com", UserRole.LAWYER),
        "client": _login(client, db_session, "n-client@gmail.com", UserRole.CLIENT),
        "other": _login(client, db_session, "n-other@gmail.com", UserRole.STUDENT),
    }


def _new_case(client, people, **extra):
    body = {"title": "Sana v. Bilal", "case_type": "divorce", **extra}
    r = client.post("/api/v1/cases", json=body, headers=people["lawyer"])
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ------------------------------------------------------------------ events

def test_creating_a_case_with_a_client_and_a_hearing_tells_the_client_not_the_lawyer(client, db_session, people, sent):
    hearing = (date.today() + timedelta(days=10)).isoformat()
    _new_case(client, people, client_email="n-client@gmail.com", next_hearing_date=hearing)
    kinds = sorted(n.kind for n in _mine(db_session, "n-client@gmail.com"))
    assert kinds == ["client_assigned", "hearing_set"]
    assert _mine(db_session, "n-lawyer@gmail.com") == []                        # the actor is not told
    assert {s[0] for s in sent} == {"n-client@gmail.com"} and len(sent) == 2


def test_status_change_and_hearing_change_tell_the_client(client, db_session, people, sent):
    cid = _new_case(client, people, client_email="n-client@gmail.com")
    r = client.patch(f"/api/v1/cases/{cid}/status", json={"status": "in_progress"}, headers=people["lawyer"])
    assert r.status_code == 200, r.text
    [status] = _mine(db_session, "n-client@gmail.com", "case_status")
    assert status.body == "Assigned to In progress." and status.link == f"/cases/{cid}"
    r = client.patch(f"/api/v1/cases/{cid}", json={"next_hearing_date": "2027-01-15"}, headers=people["lawyer"])
    assert r.status_code == 200, r.text
    [hearing] = _mine(db_session, "n-client@gmail.com", "hearing_set")
    assert "15 Jan 2027" in hearing.body


def test_hearing_set_notification_text_has_date_time_and_venue(client, db_session, people, sent):
    hearing = (date.today() + timedelta(days=10)).isoformat()
    _new_case(client, people, client_email="n-client@gmail.com", next_hearing_date=hearing,
             next_hearing_time="10:30", hearing_venue="Lahore Family Court, Room 4")
    [n] = _mine(db_session, "n-client@gmail.com", "hearing_set")
    assert "10:30" in n.body and "Lahore Family Court, Room 4" in n.body
    assert hearing[:4] in n.body  # the year, so the date itself is in there too


def test_assigning_a_client_later_tells_them_and_the_automatic_status_change(client, db_session, people, sent):
    cid = _new_case(client, people)
    r = client.post(f"/api/v1/cases/{cid}/assign-client", json={"client_email": "n-client@gmail.com"}, headers=people["lawyer"])
    assert r.status_code == 200, r.text
    kinds = sorted(n.kind for n in _mine(db_session, "n-client@gmail.com"))
    assert kinds == ["case_status", "client_assigned"]


def test_analysis_done_tells_the_uploader_and_the_case_people(db_session, people, sent):
    lawyer, client_id = _uid(db_session, "n-lawyer@gmail.com"), _uid(db_session, "n-client@gmail.com")
    case = Case(title="Custody", case_type=CaseType.CUSTODY, assigned_lawyer_id=lawyer, client_id=client_id)
    db_session.add(case)
    db_session.commit()
    NotificationService(db_session).analysis_done(uuid.uuid4(), "plaint.pdf", lawyer, case)
    db_session.commit()
    assert len(_mine(db_session, "n-lawyer@gmail.com", "analysis_done")) == 1         # the uploader, told once
    assert len(_mine(db_session, "n-client@gmail.com", "analysis_done")) == 1
    NotificationService(db_session).analysis_done(uuid.uuid4(), "lease.txt", client_id, None)
    db_session.commit()
    assert [n.link for n in _mine(db_session, "n-client@gmail.com", "analysis_done")].count("/documents") == 1


def test_the_analyze_route_creates_the_notification(client, db_session, people, sent, monkeypatch, tmp_path):
    from app.api.v1 import documents as documents_api
    from app.core.config import settings

    class MockAI:
        enabled = True

        def summarise(self, text, hint="", *, focus_gaps=False):
            return "1) Summary\nA lease.\n4) Key clauses\n- Rent\n5) Risk flags\n- No notice period"

    class _Session:
        def __enter__(self):
            return db_session

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "REASONING_V2", False)
    monkeypatch.setattr(documents_api, "get_ai_client", lambda: MockAI())
    monkeypatch.setattr(documents_api, "SessionLocal", _Session)
    monkeypatch.setattr(documents_api.ner, "extract_entities", lambda text: documents_api.ner.NerResult(available=False))
    r = client.post("/api/v1/documents/upload", headers=people["lawyer"],
                    files={"file": ("lease.txt", b"The tenant shall pay rent.", "text/plain")})
    a = client.post(f"/api/v1/documents/{r.json()['id']}/analyze", headers=people["lawyer"])
    assert a.status_code == 200, a.text
    [n] = _mine(db_session, "n-lawyer@gmail.com", "analysis_done")
    assert n.title == "Document analysis finished: lease.txt"


# ------------------------------------------------------------------ email

def test_no_smtp_means_logged_not_sent(client, db_session, people, sent, monkeypatch):
    monkeypatch.setattr(mail, "_smtp_configured", lambda: False)
    _new_case(client, people, client_email="n-client@gmail.com")
    assert sent == [] and len(_mine(db_session, "n-client@gmail.com")) == 1          # still stored in-app


def test_a_rolled_back_change_sends_no_email(db_session, people, sent):
    NotificationService(db_session).notify(_uid(db_session, "n-client@gmail.com"), "case_status", "x")
    db_session.rollback()
    db_session.commit()
    assert sent == []


def test_email_off_by_setting(db_session, people, sent, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL", False)
    NotificationService(db_session).notify(_uid(db_session, "n-client@gmail.com"), "case_status", "x")
    db_session.commit()
    assert sent == []


# ------------------------------------------------------------------ API

def test_list_count_and_mark_read(client, db_session, people, sent):
    me = _uid(db_session, "n-client@gmail.com")
    svc = NotificationService(db_session)
    for i in range(3):
        svc.notify(me, "case_status", f"N{i}")
    db_session.commit()
    h = people["client"]
    assert client.get("/api/v1/notifications/unread-count", headers=h).json() == {"unread": 3}
    items = client.get("/api/v1/notifications", headers=h).json()
    assert len(items) == 3 and all(i["read_at"] is None for i in items)
    one = client.post(f"/api/v1/notifications/{items[0]['id']}/read", headers=h)
    assert one.status_code == 200 and one.json()["read_at"]
    assert client.get("/api/v1/notifications/unread-count", headers=h).json() == {"unread": 2}
    assert len(client.get("/api/v1/notifications?unread_only=true", headers=h).json()) == 2
    assert client.post("/api/v1/notifications/read-all", headers=h).json() == {"marked": 2}
    assert client.get("/api/v1/notifications/unread-count", headers=h).json() == {"unread": 0}


def test_a_user_cannot_read_or_mark_someone_elses(client, db_session, people, sent):
    n = NotificationService(db_session).notify(_uid(db_session, "n-client@gmail.com"), "case_status", "private")
    db_session.commit()
    h = people["other"]
    assert client.get("/api/v1/notifications", headers=h).json() == []
    assert client.post(f"/api/v1/notifications/{n.id}/read", headers=h).status_code == 404
    client.post("/api/v1/notifications/read-all", headers=h)
    db_session.refresh(n)
    assert n.read_at is None


def test_notifications_need_login(client):
    assert client.get("/api/v1/notifications").status_code == 401
    assert client.get("/api/v1/notifications/unread-count").status_code == 401


# ------------------------------------------------------------------ the daily job

def test_hearing_reminders_once_per_hearing_for_open_cases_only(db_session, people, sent):
    lawyer, client_id = _uid(db_session, "n-lawyer@gmail.com"), _uid(db_session, "n-client@gmail.com")
    today = date(2026, 12, 5)
    soon = Case(title="Soon", case_type=CaseType.DIVORCE, assigned_lawyer_id=lawyer, client_id=client_id,
                next_hearing_date=today + timedelta(days=1), status=CaseStatus.HEARING_SCHEDULED)
    later = Case(title="Later", case_type=CaseType.DIVORCE, assigned_lawyer_id=lawyer,
                 next_hearing_date=today + timedelta(days=5))
    closed = Case(title="Closed", case_type=CaseType.DIVORCE, assigned_lawyer_id=lawyer,
                  next_hearing_date=today, status=CaseStatus.CLOSED)
    past = Case(title="Past", case_type=CaseType.DIVORCE, assigned_lawyer_id=lawyer, next_hearing_date=today - timedelta(days=1))
    db_session.add_all([soon, later, closed, past])
    db_session.commit()
    svc = NotificationService(db_session)
    assert svc.run_hearing_reminders(today=today, days=2) == 2                  # the lawyer and the client of "Soon"
    [n] = _mine(db_session, "n-client@gmail.com", "hearing_near")
    assert n.title == "Hearing tomorrow: Soon"
    assert svc.run_hearing_reminders(today=today, days=2) == 0                  # a second run sends nothing again
    assert len(sent) == 2


def test_a_changed_time_sends_a_new_reminder_but_an_unchanged_hearing_does_not(db_session, people, sent):
    lawyer, client_id = _uid(db_session, "n-lawyer@gmail.com"), _uid(db_session, "n-client@gmail.com")
    today = date(2026, 12, 5)
    case = Case(title="Soon", case_type=CaseType.DIVORCE, assigned_lawyer_id=lawyer, client_id=client_id,
               next_hearing_date=today + timedelta(days=1), next_hearing_time=time(10, 0),
               status=CaseStatus.HEARING_SCHEDULED)
    db_session.add(case)
    db_session.commit()
    svc = NotificationService(db_session)
    assert svc.run_hearing_reminders(today=today, days=2) == 2            # the lawyer and the client
    assert svc.run_hearing_reminders(today=today, days=2) == 0            # unchanged hearing: no duplicate

    case.next_hearing_time = time(11, 30)
    db_session.commit()
    assert svc.run_hearing_reminders(today=today, days=2) == 2            # time changed: a fresh reminder
    [n] = [n for n in _mine(db_session, "n-client@gmail.com", "hearing_near") if "11:30" in n.body]
    assert n


def test_job_timing():
    now = datetime(2026, 12, 5, 2, 30, tzinfo=UTC)
    assert hearing_reminders.seconds_until_next_run(now, 3) == 30 * 60
    assert hearing_reminders.seconds_until_next_run(now.replace(hour=4), 3) == 22.5 * 3600


# ------------------------------------------------------------------ the migration

def test_migration_creates_and_drops_the_table():
    import importlib.util
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from app.db.base import Base

    path = Path(__file__).parents[2] / "alembic" / "versions" / "f2c8a4d6b913_notifications.py"
    spec = importlib.util.spec_from_file_location("mig_notifications", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.down_revision == "a3c5e7f90b12"
    eng = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(eng, tables=[t for n, t in Base.metadata.tables.items() if n != "notifications"])
    with eng.begin() as conn:
        mig.op = Operations(MigrationContext.configure(conn))
        mig.upgrade()
        assert "notifications" in inspect(conn).get_table_names()
        assert "ix_notifications_user_read" in {i["name"] for i in inspect(conn).get_indexes("notifications")}
        mig.downgrade()
        assert "notifications" not in inspect(conn).get_table_names()
