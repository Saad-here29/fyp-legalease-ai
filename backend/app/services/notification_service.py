"""Notifications (Phase 4B): stored in-app for every role; emailed when SMTP is configured, else logged.

Events (who is told):
    hearing_set      a case's next hearing date is set or changed   -> the case's lawyer and client, not the actor
    case_status      a case's status changes                         -> the lawyer and client, not the actor
    client_assigned  a client is linked to a case                    -> that client
    analysis_done    a document analysis finishes                    -> the uploader, the case's lawyer and client
    hearing_near     the daily job: a hearing is HEARING_REMINDER_DAYS days away or fewer -> lawyer and client

A notification is added to the caller's session and saved by the caller's commit. Its email is queued on
the session and sent only AFTER that commit succeeds (a rolled-back change sends nothing)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import NotFound
from app.core.logging import logger
from app.models.case import Case
from app.models.enums import CaseStatus
from app.models.notification import Notification
from app.models.user import User
from app.repositories.notification_repository import NotificationRepository
from app.services.hearing_text import hearing_phrase, hearing_snapshot
from app.utils import email as mail

_MAIL_KEY = "pending_notification_mail"
KINDS = ("hearing_set", "hearing_near", "case_status", "client_assigned", "analysis_done")
STATUS_TEXT = {"created": "Created", "assigned": "Assigned", "in_progress": "In progress",
               "hearing_scheduled": "Hearing scheduled", "closed": "Closed"}


def send_email(to_email: str, subject: str, html: str, text: str) -> None:
    """The mail call, kept in one place so tests can replace it."""
    mail.send_email_async(to_email, subject, html, text)


@event.listens_for(Session, "after_commit")
def _send_after_commit(session: Session) -> None:
    for to_email, user_id, subject, text in session.info.pop(_MAIL_KEY, []):
        if mail._smtp_configured():
            html = "<p>" + "</p><p>".join(line for line in text.split("\n") if line) + "</p>"
            send_email(to_email, subject, html, text)
        else:
            logger.info(f"Notification email not sent (SMTP not configured): user {user_id}, subject {subject!r}")


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session: Session) -> None:
    session.info.pop(_MAIL_KEY, None)


def case_link(case_id: uuid.UUID) -> str:
    """Frontend path for a case, used as a notification's link."""
    return f"/cases/{case_id}"


class NotificationService:
    """Creates and reads in-app/email notifications for cases and documents."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = NotificationRepository(db)

    # ------------------------------------------------------------ creating

    def notify(self, user_id: uuid.UUID, kind: str, title: str, body: str = "", *, case_id: uuid.UUID | None = None,
               link: str | None = None, dedupe_key: str | None = None) -> Notification | None:
        """Add one notification (saved by the caller's commit). None when dedupe_key was already used."""
        if kind not in KINDS:
            raise ValueError(f"unknown notification kind {kind!r}")
        if dedupe_key and self.repo.key_exists(user_id, dedupe_key):
            return None
        n = Notification(user_id=user_id, kind=kind, title=title[:200], body=body, case_id=case_id, link=link,
                         dedupe_key=dedupe_key)
        self.db.add(n)
        if settings.NOTIFICATION_EMAIL:
            user = self.db.get(User, user_id)
            if user is not None and user.email:
                text = f"{title}\n{body}\n\nOpen LegalEase AI to see it." if body else f"{title}\n\nOpen LegalEase AI to see it."
                self.db.info.setdefault(_MAIL_KEY, []).append((user.email, str(user_id), f"LegalEase AI: {title}"[:150], text))
        return n

    def notify_case(self, case: Case, kind: str, title: str, body: str = "", *, actor_id: uuid.UUID | None = None,
                    extra: tuple[uuid.UUID | None, ...] = (), dedupe_key: str | None = None) -> list[Notification]:
        """Tell the case's lawyer and client (and `extra` users), each once, never the actor."""
        out, seen = [], set()
        for uid in (case.assigned_lawyer_id, case.client_id, *extra):
            if uid is None or uid in seen or uid == actor_id:
                continue
            seen.add(uid)
            n = self.notify(uid, kind, title, body, case_id=case.id, link=case_link(case.id), dedupe_key=dedupe_key)
            if n is not None:
                out.append(n)
        return out

    # The events, one function each, so the callers stay one line.

    def hearing_set(self, case: Case, actor_id: uuid.UUID | None) -> None:
        """Notify the case's lawyer and client that the hearing date/time/venue was set or changed."""
        snap = hearing_snapshot(case)
        phrase = hearing_phrase(snap["next_hearing_date"], snap["next_hearing_time"], snap["hearing_venue"])
        body = f"Hearing on {phrase}." if phrase else "Next hearing: not set."
        self.notify_case(case, "hearing_set", f"Hearing date set: {case.title}", body, actor_id=actor_id)

    def case_status(self, case: Case, old: str, new: str, actor_id: uuid.UUID | None) -> None:
        """Notify the case's lawyer and client that its status changed from `old` to `new`."""
        self.notify_case(case, "case_status", f"Case status changed: {case.title}",
                         f"{STATUS_TEXT.get(old, old)} to {STATUS_TEXT.get(new, new)}.", actor_id=actor_id)

    def client_assigned(self, case: Case, client_id: uuid.UUID) -> None:
        """Notify a client that they were linked to a case."""
        self.notify(client_id, "client_assigned", f"You were added to a case: {case.title}",
                    "Your lawyer linked you to this case.", case_id=case.id, link=case_link(case.id))

    def analysis_done(self, document_id: uuid.UUID, file_name: str, uploader_id: uuid.UUID,
                      case: Case | None) -> None:
        """Notify that a document's analysis finished: the uploader alone if it has
        no case, otherwise the case's lawyer and client plus the uploader."""
        title = f"Document analysis finished: {file_name}"[:200]
        if case is None:
            self.notify(uploader_id, "analysis_done", title, "The summary and review points are ready.",
                        link="/documents")
        else:
            # A long job: the uploader is told even when they asked for it.
            self.notify_case(case, "analysis_done", title, "The summary and review points are ready.",
                             extra=(uploader_id,))

    # ------------------------------------------------------------ the daily job

    def run_hearing_reminders(self, today: date | None = None, days: int | None = None) -> int:
        """One reminder per hearing date to the lawyer and the client of every open case whose next hearing
        is today or within `days` days. Safe to run more than once a day (dedupe_key). Commits."""
        today = today or datetime.now(UTC).date()
        days = settings.HEARING_REMINDER_DAYS if days is None else days
        cases = self.db.execute(select(Case).where(
            Case.next_hearing_date.is_not(None), Case.next_hearing_date >= today,
            Case.next_hearing_date <= today + timedelta(days=days), Case.status != CaseStatus.CLOSED)).scalars().all()
        made = 0
        for case in cases:
            left = (case.next_hearing_date - today).days
            when = "today" if left == 0 else ("tomorrow" if left == 1 else f"in {left} days")
            snap = hearing_snapshot(case)
            phrase = hearing_phrase(snap["next_hearing_date"], snap["next_hearing_time"], snap["hearing_venue"])
            # The key includes time and venue, not just the date: a changed
            # time/venue must send a fresh reminder, but an unchanged hearing
            # (even re-run the same day) must not duplicate.
            made += len(self.notify_case(
                case, "hearing_near", f"Hearing {when}: {case.title}", f"Hearing on {phrase}.",
                dedupe_key=f"hearing_near:{case.id}:{snap['next_hearing_date']}:"
                           f"{snap['next_hearing_time']}:{snap['hearing_venue']}"))
        try:
            self.db.commit()
        except IntegrityError:            # another worker made the same reminder at the same moment
            self.db.rollback()
            logger.info("Hearing reminders: a reminder already existed (another worker); skipped.")
            return 0
        logger.info(f"Hearing reminders: {made} sent for {len(cases)} case(s).")
        return made

    # ------------------------------------------------------------ reading (the API)

    def list(self, user: User, *, unread_only: bool = False, limit: int = 20) -> list[Notification]:
        """This user's notifications, newest first, capped to at most 100."""
        return self.repo.list_for_user(user.id, unread_only=unread_only, limit=max(1, min(limit, 100)))

    def unread_count(self, user: User) -> int:
        """Count of this user's unread notifications."""
        return self.repo.count_unread(user.id)

    def mark_read(self, notification_id: uuid.UUID, user: User) -> Notification:
        """Mark one of this user's notifications as read (idempotent). Raises NotFound
        if it doesn't exist or belongs to someone else."""
        n = self.repo.get_for_user(notification_id, user.id)
        if n is None:                       # someone else's notification looks the same as a missing one
            raise NotFound("Notification not found.")
        if n.read_at is None:
            n.read_at = datetime.now(UTC)
            self.db.commit()
            self.db.refresh(n)
        return n

    def mark_all_read(self, user: User) -> int:
        """Mark all of this user's unread notifications as read. Returns the count updated."""
        count = self.repo.mark_all_read(user.id)
        self.db.commit()
        return count
