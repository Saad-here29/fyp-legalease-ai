"""Case management service — CRUD, state machine, RBAC, timeline.

Implements the case lifecycle from Final Report § 4.1 / FR-CM06:
    CREATED -> ASSIGNED -> IN_PROGRESS -> HEARING_SCHEDULED -> CLOSED

Every state change, client assignment, and creation is logged to
ActivityLog so we can render an auditable timeline back to both the
lawyer and the client.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    AlreadyExists,
    EditConflict,
    IllegalStateTransition,
    NotAuthorized,
    NotFound,
    ValidationFailed,
)
from app.models.audit import ActivityLog
from app.models.case import Case, CaseParticipant
from app.models.document import Document
from app.models.enums import CaseStatus, RoleInCase, UserRole
from app.models.user import User
from app.schemas.cases import CaseCreate, CaseDetail, CaseDetailsUpdate, CaseRead, CaseTimelineEntry
from app.services.hearing_text import hearing_phrase, hearing_snapshot
from app.services.notification_service import NotificationService

_DETAIL_FIELDS = ("title", "description", "court_code", "filing_date", "case_number",
                  "petitioner", "respondent", "next_hearing_date", "next_hearing_time", "hearing_venue")
_HEARING_FIELDS = frozenset({"next_hearing_date", "next_hearing_time", "hearing_venue"})

_ALLOWED_TRANSITIONS: dict[CaseStatus, set[CaseStatus]] = {
    CaseStatus.CREATED: {CaseStatus.ASSIGNED, CaseStatus.IN_PROGRESS, CaseStatus.CLOSED},
    CaseStatus.ASSIGNED: {CaseStatus.IN_PROGRESS, CaseStatus.HEARING_SCHEDULED, CaseStatus.CLOSED},
    CaseStatus.IN_PROGRESS: {CaseStatus.HEARING_SCHEDULED, CaseStatus.CLOSED},
    CaseStatus.HEARING_SCHEDULED: {CaseStatus.IN_PROGRESS, CaseStatus.CLOSED},
    CaseStatus.CLOSED: set(),
}


def _bare(dt: datetime) -> datetime:
    """Strip tzinfo so a naive SQLite-read timestamp and a client-sent one
    (which may carry a 'Z'/offset) compare as the same instant in UTC."""
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


def _illegal_transition(frm: CaseStatus, to: CaseStatus) -> IllegalStateTransition:
    allowed = ", ".join(s.value for s in _ALLOWED_TRANSITIONS[frm]) or "none (terminal state)"
    return IllegalStateTransition(
        message=f"Cannot transition case from {frm.value} to {to.value}.",
        hint=f"Allowed transitions from {frm.value}: {allowed}.",
    )


class CaseService:
    """All case operations live here. Routers stay thin."""

    def __init__(self, db: Session) -> None:
        self.db = db

    # ----- Read ----------------------------------------------------------

    def list_for_user(self, user: User) -> list[Case]:
        """Cases visible to this user: for lawyers, assigned or participating cases;
        for clients, their own cases. Returns an empty list for any other role."""
        if user.role == UserRole.LAWYER:
            stmt = select(Case).where(
                or_(
                    Case.assigned_lawyer_id == user.id,
                    Case.id.in_(
                        select(CaseParticipant.case_id).where(
                            CaseParticipant.user_id == user.id
                        )
                    ),
                )
            )
        elif user.role == UserRole.CLIENT:
            stmt = select(Case).where(Case.client_id == user.id)
        else:
            return []
        return list(self.db.scalars(stmt.order_by(Case.updated_at.desc())))

    def get(self, case_id: uuid.UUID, user: User) -> Case:
        """Fetch a case the user may view. Raises NotFound if missing, NotAuthorized if denied."""
        case = self.db.get(Case, case_id)
        if case is None:
            raise NotFound("Case not found.")
        self._assert_can_view(case, user)
        return case

    def detail(self, case_id: uuid.UUID, user: User) -> CaseDetail:
        """Case view enriched with lawyer/client names, emails, and document count."""
        case = self.get(case_id, user)
        lawyer = self.db.get(User, case.assigned_lawyer_id) if case.assigned_lawyer_id else None
        client = self.db.get(User, case.client_id) if case.client_id else None
        doc_count = (
            self.db.query(Document).filter(Document.case_id == case.id).count()
        )
        # Every CaseRead field from the row, so a new column can't be left out
        # (case number and the new fields were, until 2026-10-06).
        return CaseDetail(
            **CaseRead.model_validate(case).model_dump(),
            lawyer_name=lawyer.full_name if lawyer else None,
            lawyer_email=lawyer.email if lawyer else None,
            client_name=client.full_name if client else None,
            client_email=client.email if client else None,
            document_count=doc_count,
        )

    def timeline(self, case_id: uuid.UUID, user: User) -> list[CaseTimelineEntry]:
        """Build the case's chronological history from its creation, activity log
        entries (status/client/hearing/details/research changes), and document uploads."""
        case = self.get(case_id, user)
        entries: list[CaseTimelineEntry] = []

        logs = (
            self.db.query(ActivityLog)
            .filter(
                ActivityLog.entity_type == "case",
                ActivityLog.entity_id == case.id,
            )
            .order_by(ActivityLog.created_at.asc())
            .all()
        )
        documents = (
            self.db.query(Document)
            .filter(Document.case_id == case.id)
            .order_by(Document.created_at.asc())
            .all()
        )
        # Every actor's name in one query, not one per person (each round
        # trip to the database costs 0.2-0.4 s; Oct 2026 quality pass, R4).
        names = self._names(
            {case.assigned_lawyer_id}
            | {log.user_id for log in logs}
            | {doc.uploaded_by_id for doc in documents}
        )

        # Creation event
        entries.append(
            CaseTimelineEntry(
                timestamp=case.created_at,
                kind="CREATED",
                title="Case opened",
                description=f"Filed as {case.case_type.value}"
                + (f" at {case.court_code}" if case.court_code else ""),
                actor_name=names.get(case.assigned_lawyer_id),
            )
        )

        # Activity log events for this case
        for log in logs:
            actor_name = names.get(log.user_id)
            if log.action == "CASE_STATUS_CHANGED":
                old = (log.old_values or {}).get("status")
                new = (log.new_values or {}).get("status")
                automatic = (log.new_values or {}).get("automatic")
                entries.append(
                    CaseTimelineEntry(
                        timestamp=log.created_at,
                        kind="STATUS",
                        title=f"Status: {old} → {new}",
                        description="Automatic — a client was linked to the case" if automatic else None,
                        actor_name=actor_name,
                    )
                )
            elif log.action == "CASE_CLIENT_ASSIGNED":
                new_email = (log.new_values or {}).get("client_email")
                entries.append(
                    CaseTimelineEntry(
                        timestamp=log.created_at,
                        kind="CLIENT_ASSIGNED",
                        title="Client linked to case",
                        description=new_email,
                        actor_name=actor_name,
                    )
                )
            elif log.action == "CASE_HEARING_SET":
                new_vals, old_vals = log.new_values or {}, log.old_values or {}
                new_phrase = hearing_phrase(
                    new_vals.get("next_hearing_date"), new_vals.get("next_hearing_time"), new_vals.get("hearing_venue")
                )
                old_phrase = hearing_phrase(
                    old_vals.get("next_hearing_date"), old_vals.get("next_hearing_time"), old_vals.get("hearing_venue")
                )
                entries.append(
                    CaseTimelineEntry(
                        timestamp=log.created_at,
                        kind="HEARING",
                        title=f"Hearing on {new_phrase}" if new_phrase else "Next hearing date removed",
                        description=f"Was {old_phrase}" if old_phrase else None,
                        actor_name=actor_name,
                    )
                )
            elif log.action == "CASE_DETAILS_UPDATED":
                changed = ", ".join(k.replace("_", " ") for k in (log.new_values or {}))
                entries.append(
                    CaseTimelineEntry(
                        timestamp=log.created_at,
                        kind="DETAILS",
                        title="Case details updated",
                        description=changed.replace("court code", "court").replace("description", "summary"),
                        actor_name=actor_name,
                    )
                )
            elif log.action == "RESEARCH_SAVED_TO_CASE":
                title = (log.new_values or {}).get("title") or "Authority saved"
                entries.append(
                    CaseTimelineEntry(
                        timestamp=log.created_at,
                        kind="NOTE",
                        title=f"Research saved: {title}",
                        description=(log.new_values or {}).get("excerpt"),
                        actor_name=actor_name,
                    )
                )

        # Document upload events
        for doc in documents:
            entries.append(
                CaseTimelineEntry(
                    timestamp=doc.created_at,
                    kind="DOCUMENT",
                    title=f"Document uploaded: {doc.file_name}",
                    description=f"{doc.document_type.value} · {doc.file_size_bytes} bytes",
                    actor_name=names.get(doc.uploaded_by_id),
                )
            )

        entries.sort(key=lambda e: e.timestamp)
        return entries

    def _names(self, user_ids: set) -> dict:
        """{user id: full name} for the given ids, in a single query."""
        ids = [i for i in user_ids if i is not None]
        if not ids:
            return {}
        rows = self.db.query(User.id, User.full_name).filter(User.id.in_(ids)).all()
        return dict(rows)

    # ----- Write ---------------------------------------------------------

    def create(self, payload: CaseCreate, creator: User) -> Case:
        """Create a case for a lawyer, optionally resolving/linking a client by id or
        email. Auto-assigns status to ASSIGNED when a client is linked up front,
        and logs/notifies accordingly. Raises NotAuthorized if the creator isn't a lawyer."""
        if creator.role != UserRole.LAWYER:
            raise NotAuthorized("Only lawyers can create cases.")

        # Resolve client by email if provided
        client: User | None = None
        if payload.client_id:
            client = self.db.get(User, payload.client_id)
            if client is None or client.role != UserRole.CLIENT:
                raise NotFound("Client not found.")
        elif payload.client_email:
            client = (
                self.db.query(User)
                .filter(User.email == payload.client_email)
                .first()
            )
            if client is None:
                raise NotFound(
                    message="No registered client with that email.",
                    hint="Ask them to sign up as a Client first, then assign the case.",
                )
            if client.role != UserRole.CLIENT:
                raise NotAuthorized(
                    message=f"User {payload.client_email} is not registered as a Client.",
                    hint="Only Client accounts can be linked to a case.",
                )

        case = Case(
            title=payload.title,
            description=payload.description,
            case_type=payload.case_type,
            court_code=payload.court_code,
            filing_date=payload.filing_date,
            case_number=payload.case_number,
            petitioner=payload.petitioner,
            respondent=payload.respondent,
            next_hearing_date=payload.next_hearing_date,
            next_hearing_time=payload.next_hearing_time,
            hearing_venue=payload.hearing_venue,
            assigned_lawyer_id=creator.id,
            client_id=client.id if client else None,
            status=CaseStatus.ASSIGNED if client else CaseStatus.CREATED,
        )
        self.db.add(case)
        self.db.flush()

        self._log(creator.id, "CASE_CREATED", case.id,
                  new_values={"title": case.title, "case_type": case.case_type.value})
        self.db.add(
            CaseParticipant(
                case_id=case.id, user_id=creator.id, role_in_case=RoleInCase.LAWYER
            )
        )
        if client:
            self.db.add(
                CaseParticipant(
                    case_id=case.id,
                    user_id=client.id,
                    role_in_case=RoleInCase.CLIENT,
                )
            )
            self._log(
                creator.id,
                "CASE_CLIENT_ASSIGNED",
                case.id,
                new_values={"client_email": client.email, "client_id": str(client.id)},
            )
            self._log_automatic_assignment(creator.id, case.id)
        if payload.next_hearing_date:
            self._log(creator.id, "CASE_HEARING_SET", case.id,
                      new_values=hearing_snapshot(case))
        notes = NotificationService(self.db)
        if client:
            notes.client_assigned(case, client.id)
        if payload.next_hearing_date:
            notes.hearing_set(case, creator.id)

        self.db.commit()
        self.db.refresh(case)
        return case

    def update_details(self, case_id: uuid.UUID, payload: CaseDetailsUpdate, user: User) -> Case:
        """Assigned lawyer only, and not once the case is closed. Every change
        is audited; a hearing-date change also gets its own timeline entry."""
        case = self.get(case_id, user)
        if user.role != UserRole.LAWYER or case.assigned_lawyer_id != user.id:
            raise NotAuthorized("Only the assigned lawyer can edit this case.")
        if case.status == CaseStatus.CLOSED:
            raise IllegalStateTransition(
                message="This case is closed.",
                hint="Closed cases can't be edited.",
            )
        if payload.expected_updated_at is not None and _bare(payload.expected_updated_at) != _bare(case.updated_at):
            raise EditConflict()
        sent = payload.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
        if sent.get("title", "") is None:
            raise ValidationFailed(message="A case needs a title.", hint="Enter a title of at least 3 characters.")

        # Clearing the date clears time and venue too — neither can outlive
        # the date it belongs to.
        if "next_hearing_date" in sent and sent["next_hearing_date"] is None:
            sent["next_hearing_time"] = None
            sent["hearing_venue"] = None

        resulting_date = sent.get("next_hearing_date", case.next_hearing_date)
        resulting_time = sent.get("next_hearing_time", case.next_hearing_time)
        resulting_venue = sent.get("hearing_venue", case.hearing_venue)
        if resulting_date is None and (resulting_time is not None or resulting_venue):
            raise ValidationFailed(
                message="A hearing time or venue needs a hearing date.",
                hint="Set a hearing date, or clear the time/venue too.",
            )

        def show(v):
            """Render a value for audit logging, using isoformat for date/time types."""
            return v.isoformat() if hasattr(v, "isoformat") else v

        old_hearing = hearing_snapshot(case)
        old, new = {}, {}
        for field in _DETAIL_FIELDS:
            if field in sent and sent[field] != getattr(case, field):
                old[field], new[field] = show(getattr(case, field)), show(sent[field])
                setattr(case, field, sent[field])
        if not new:
            return case
        case.updated_at = datetime.now(UTC)
        if _HEARING_FIELDS & new.keys():
            self._log(user.id, "CASE_HEARING_SET", case.id,
                      old_values=old_hearing, new_values=hearing_snapshot(case))
            NotificationService(self.db).hearing_set(case, user.id)
        others = {k: v for k, v in new.items() if k not in _HEARING_FIELDS}
        if others:
            self._log(user.id, "CASE_DETAILS_UPDATED", case.id,
                      old_values={k: old[k] for k in others}, new_values=others)
        self.db.commit()
        self.db.refresh(case)
        return case

    def assign_client_by_email(
        self, case_id: uuid.UUID, client_email: str, user: User
    ) -> Case:
        """Link (or replace) the case's client by email. Moves a CREATED case to
        ASSIGNED and logs/notifies the change. Only the assigned lawyer may call this."""
        case = self.get(case_id, user)
        if user.role != UserRole.LAWYER or case.assigned_lawyer_id != user.id:
            raise NotAuthorized("Only the assigned lawyer can assign a client.")

        client = (
            self.db.query(User).filter(func.lower(User.email) == client_email.strip().lower()).first()
        )
        if client is None:
            raise NotFound(
                code="CLIENT_NOT_FOUND",
                message="No account found with this email.",
                hint="Ask them to sign up as a Client first, then assign the case.",
            )
        if client.role != UserRole.CLIENT:
            raise ValidationFailed(
                code="NOT_A_CLIENT_ACCOUNT",
                message=f"This account is registered as a {client.role.value} account, not a Client account.",
                hint="Only Client accounts can be linked to a case.",
            )
        if not client.is_verified or not client.is_active:
            raise ValidationFailed(
                code="CLIENT_NOT_VERIFIED",
                message="This client's account is not verified yet.",
                hint="Ask them to verify their email, then try again.",
            )
        if case.client_id == client.id:
            raise AlreadyExists(
                message="This client is already linked to this case.",
                hint="No changes were made.",
            )

        previous_email = None
        if case.client_id:
            prev = self.db.get(User, case.client_id)
            previous_email = prev.email if prev else None

        case.client_id = client.id
        became_assigned = case.status == CaseStatus.CREATED
        if became_assigned:
            case.status = CaseStatus.ASSIGNED

        existing = (
            self.db.query(CaseParticipant)
            .filter(
                CaseParticipant.case_id == case.id,
                CaseParticipant.user_id == client.id,
                CaseParticipant.role_in_case == RoleInCase.CLIENT,
            )
            .first()
        )
        if existing is None:
            self.db.add(
                CaseParticipant(
                    case_id=case.id,
                    user_id=client.id,
                    role_in_case=RoleInCase.CLIENT,
                )
            )

        self._log(
            user.id,
            "CASE_CLIENT_ASSIGNED",
            case.id,
            old_values={"client_email": previous_email} if previous_email else None,
            new_values={"client_email": client.email, "client_id": str(client.id)},
        )
        if became_assigned:
            self._log_automatic_assignment(user.id, case.id)
        notes = NotificationService(self.db)
        notes.client_assigned(case, client.id)
        if became_assigned:
            notes.case_status(case, CaseStatus.CREATED.value, CaseStatus.ASSIGNED.value, user.id)
        self.db.commit()
        self.db.refresh(case)
        return case

    def update_status(
        self, case_id: uuid.UUID, new_status: CaseStatus, user: User
    ) -> Case:
        """Move the case to a new status if the transition is allowed, logging and
        notifying the change. Raises IllegalStateTransition for a disallowed move."""
        case = self.get(case_id, user)
        if user.role != UserRole.LAWYER or case.assigned_lawyer_id != user.id:
            raise NotAuthorized("Only the assigned lawyer can change case status.")

        if new_status not in _ALLOWED_TRANSITIONS[case.status]:
            raise _illegal_transition(case.status, new_status)

        previous = case.status
        case.status = new_status
        case.updated_at = datetime.now(UTC)
        self._log(
            user.id,
            "CASE_STATUS_CHANGED",
            case.id,
            old_values={"status": previous.value},
            new_values={"status": new_status.value},
        )
        NotificationService(self.db).case_status(case, previous.value, new_status.value, user.id)
        self.db.commit()
        self.db.refresh(case)
        return case

    def save_research_to_case(
        self,
        case_id: uuid.UUID,
        user: User,
        *,
        title: str,
        citation: str | None,
        excerpt: str | None,
        source_id: str | None,
    ) -> CaseTimelineEntry:
        """Attach a Legal Research result to a case as a timeline note."""
        case = self.get(case_id, user)
        if user.role != UserRole.LAWYER or case.assigned_lawyer_id != user.id:
            raise NotAuthorized("Only the assigned lawyer can save research to a case.")

        self._log(
            user.id,
            "RESEARCH_SAVED_TO_CASE",
            case.id,
            new_values={
                "title": title,
                "citation": citation,
                "excerpt": excerpt,
                "source_id": source_id,
            },
        )
        self.db.commit()
        return CaseTimelineEntry(
            timestamp=datetime.now(UTC),
            kind="NOTE",
            title=f"Research saved: {title}",
            description=excerpt,
            actor_name=user.full_name,
        )

    # ----- Stats (used by dashboards) ------------------------------------

    def stats_for_user(self, user: User) -> dict:
        """Dashboard summary for this user: totals by status plus the next 5 upcoming hearings."""
        cases = self.list_for_user(user)
        active = [c for c in cases if c.status != CaseStatus.CLOSED]
        return {
            "total": len(cases),
            "active": len(active),
            "in_hearing": sum(
                1 for c in cases if c.status == CaseStatus.HEARING_SCHEDULED
            ),
            "closed": sum(1 for c in cases if c.status == CaseStatus.CLOSED),
            "upcoming_hearings": sorted(
                (
                    {"case_id": str(c.id), "title": c.title, "case_number": c.case_number,
                     "court": c.court_code, "date": c.next_hearing_date.isoformat()}
                    for c in active
                    if c.next_hearing_date and c.next_hearing_date >= datetime.now(UTC).date()
                ),
                key=lambda h: h["date"],
            )[:5],
        }

    # ----- Internal ------------------------------------------------------

    def _assert_can_view(self, case: Case, user: User) -> None:
        if user.role == UserRole.LAWYER:
            if case.assigned_lawyer_id == user.id:
                return
            participates = (
                self.db.query(CaseParticipant)
                .filter(
                    CaseParticipant.case_id == case.id,
                    CaseParticipant.user_id == user.id,
                )
                .first()
            )
            if participates:
                return
        elif user.role == UserRole.CLIENT and case.client_id == user.id:
            return
        raise NotAuthorized("You do not have access to this case.")

    def _log_automatic_assignment(self, user_id: uuid.UUID, case_id: uuid.UUID) -> None:
        """Linking a client moves a CREATED case to ASSIGNED on its own; record
        it like any other status change so the timeline shows it."""
        self._log(
            user_id,
            "CASE_STATUS_CHANGED",
            case_id,
            old_values={"status": CaseStatus.CREATED.value},
            new_values={"status": CaseStatus.ASSIGNED.value, "automatic": True},
        )

    def _log(
        self,
        user_id: uuid.UUID,
        action: str,
        entity_id: uuid.UUID,
        *,
        old_values: dict | None = None,
        new_values: dict | None = None,
    ) -> None:
        self.db.add(
            ActivityLog(
                user_id=user_id,
                action=action,
                entity_type="case",
                entity_id=entity_id,
                old_values=old_values,
                new_values=new_values,
            )
        )
