"""Unit tests for CaseService — covers UT-CASE-001..004 from Final Report
§ 4.3 Table 4.3. Exercises the case lifecycle state machine, RBAC, and
client-by-email assignment."""

import pytest

from app.core.exceptions import AlreadyExists, IllegalStateTransition, NotAuthorized
from app.core.security import hash_password
from app.models.enums import CaseStatus, CaseType, UserRole
from app.models.user import User
from app.schemas.cases import CaseCreate
from app.services.case_service import CaseService


@pytest.fixture
def lawyer(db_session):
    u = User(
        email="counsel@gmail.com",
        password_hash=hash_password("x"),
        full_name="Adv. Counsel",
        role=UserRole.LAWYER,
        is_active=True,
        is_verified=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


@pytest.fixture
def client_user(db_session):
    u = User(
        email="client@gmail.com",
        password_hash=hash_password("x"),
        full_name="Client Person",
        role=UserRole.CLIENT,
        is_active=True,
        is_verified=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


# ============================================================
# UT-CASE-001: lawyer can create a case
# ============================================================
def test_lawyer_creates_case_in_created_state(db_session, lawyer):
    svc = CaseService(db_session)
    case = svc.create(
        CaseCreate(
            title="Khan v. Khan — Custody",
            case_type=CaseType.CUSTODY,
            description="Test matter",
        ),
        lawyer,
    )

    assert case.title == "Khan v. Khan — Custody"
    assert case.assigned_lawyer_id == lawyer.id
    assert case.client_id is None
    # No client supplied → CREATED. With client → ASSIGNED.
    assert case.status == CaseStatus.CREATED


# ============================================================
# UT-CASE-002: lawyer creating case WITH client_email auto-promotes to ASSIGNED
# ============================================================
def test_create_with_client_email_auto_assigns(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    case = svc.create(
        CaseCreate(
            title="Property Dispute",
            case_type=CaseType.INHERITANCE,
            client_email=client_user.email,
        ),
        lawyer,
    )

    assert case.client_id == client_user.id
    assert case.status == CaseStatus.ASSIGNED


# ============================================================
# UT-CASE-003: state machine enforces allowed transitions only
# ============================================================
def test_status_transitions_follow_state_machine(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    case = svc.create(
        CaseCreate(
            title="Custody",
            case_type=CaseType.CUSTODY,
            client_email=client_user.email,
        ),
        lawyer,
    )

    # ASSIGNED → IN_PROGRESS allowed
    case = svc.update_status(case.id, CaseStatus.IN_PROGRESS, lawyer)
    assert case.status == CaseStatus.IN_PROGRESS

    # IN_PROGRESS → HEARING_SCHEDULED allowed
    case = svc.update_status(case.id, CaseStatus.HEARING_SCHEDULED, lawyer)
    assert case.status == CaseStatus.HEARING_SCHEDULED

    # HEARING_SCHEDULED → CLOSED allowed
    case = svc.update_status(case.id, CaseStatus.CLOSED, lawyer)
    assert case.status == CaseStatus.CLOSED

    # CLOSED is terminal — any further transition raises
    with pytest.raises(IllegalStateTransition):
        svc.update_status(case.id, CaseStatus.IN_PROGRESS, lawyer)


# ============================================================
# UT-CASE-004: RBAC — client cannot create cases
# ============================================================
def test_client_cannot_create_case(db_session, client_user):
    svc = CaseService(db_session)
    with pytest.raises(NotAuthorized):
        svc.create(
            CaseCreate(title="Self-filed", case_type=CaseType.DIVORCE),
            client_user,
        )


# ============================================================
# Client list_for_user only sees their own cases
# ============================================================
def test_client_only_sees_own_cases(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    svc.create(
        CaseCreate(
            title="Their case",
            case_type=CaseType.MAINTENANCE,
            client_email=client_user.email,
        ),
        lawyer,
    )
    # A case for some OTHER client should not appear in this client's list
    other = User(
        email="other@gmail.com",
        password_hash=hash_password("x"),
        full_name="Other",
        role=UserRole.CLIENT,
        is_active=True,
        is_verified=True,
    )
    db_session.add(other)
    db_session.commit()
    svc.create(
        CaseCreate(
            title="Other client's case",
            case_type=CaseType.DIVORCE,
            client_email=other.email,
        ),
        lawyer,
    )

    cases = svc.list_for_user(client_user)
    assert len(cases) == 1
    assert cases[0].title == "Their case"


# ============================================================
# Automatic CREATED -> ASSIGNED is on the timeline (Oct 2026 audit: the
# status changed silently when a client was linked)
# ============================================================
def _status_entries(svc, case, user):
    return [e for e in svc.timeline(case.id, user) if e.kind == "STATUS"]


def test_linking_a_client_logs_the_automatic_assignment(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    assert _status_entries(svc, case, lawyer) == []

    svc.assign_client_by_email(case.id, client_user.email, lawyer)
    [entry] = _status_entries(svc, case, lawyer)
    assert entry.title == "Status: created → assigned"
    assert entry.description == "Automatic — a client was linked to the case"
    assert entry.actor_name == lawyer.full_name


def test_creating_with_a_client_logs_the_automatic_assignment(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    case = svc.create(
        CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE, client_email=client_user.email), lawyer
    )
    [entry] = _status_entries(svc, case, lawyer)
    assert entry.title == "Status: created → assigned"
    assert entry.description.startswith("Automatic")


def test_relinking_on_an_assigned_case_logs_no_status_change(db_session, lawyer, client_user):
    """Re-linking the SAME client is now a friendly no-op (AlreadyExists, 409),
    not a silent repeat — so it still produces no new STATUS entry."""
    svc = CaseService(db_session)
    case = svc.create(
        CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE, client_email=client_user.email), lawyer
    )
    with pytest.raises(AlreadyExists):
        svc.assign_client_by_email(case.id, client_user.email, lawyer)
    assert len(_status_entries(svc, case, lawyer)) == 1


def test_manual_status_change_has_no_automatic_note(db_session, lawyer):
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    svc.update_status(case.id, CaseStatus.IN_PROGRESS, lawyer)
    [entry] = _status_entries(svc, case, lawyer)
    assert entry.description is None


# ============================================================
# assign_client_by_email: distinct, specific errors (not one generic
# "no access" message for every failure)
# ============================================================

def test_assign_unregistered_email_is_client_not_found(db_session, lawyer):
    from app.core.exceptions import NotFound
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    with pytest.raises(NotFound) as exc:
        svc.assign_client_by_email(case.id, "nobody@gmail.com", lawyer)
    assert exc.value.status_code == 404
    assert exc.value.code == "CLIENT_NOT_FOUND"
    assert exc.value.message == "No account found with this email."


def test_assign_a_non_client_account_is_rejected(db_session, lawyer):
    from app.core.exceptions import ValidationFailed
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    student = User(email="student@gmail.com", password_hash=hash_password("x"), full_name="Student",
                   role=UserRole.STUDENT, is_active=True, is_verified=True)
    db_session.add(student)
    db_session.commit()
    with pytest.raises(ValidationFailed) as exc:
        svc.assign_client_by_email(case.id, "student@gmail.com", lawyer)
    assert exc.value.status_code == 422
    assert exc.value.code == "NOT_A_CLIENT_ACCOUNT"
    assert "student" in exc.value.message


def test_assign_an_unverified_client_is_rejected(db_session, lawyer):
    from app.core.exceptions import ValidationFailed
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    unverified = User(email="unverified@gmail.com", password_hash=hash_password("x"), full_name="Unverified",
                      role=UserRole.CLIENT, is_active=True, is_verified=False)
    db_session.add(unverified)
    db_session.commit()
    with pytest.raises(ValidationFailed) as exc:
        svc.assign_client_by_email(case.id, "unverified@gmail.com", lawyer)
    assert exc.value.status_code == 422
    assert exc.value.code == "CLIENT_NOT_VERIFIED"


def test_assign_the_same_client_again_is_a_friendly_no_op(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    svc.assign_client_by_email(case.id, client_user.email, lawyer)
    with pytest.raises(AlreadyExists) as exc:
        svc.assign_client_by_email(case.id, client_user.email, lawyer)
    assert exc.value.status_code == 409


def test_assign_by_a_lawyer_who_is_not_assigned_to_the_case_has_no_access(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    other_lawyer = User(email="other-lawyer@gmail.com", password_hash=hash_password("x"), full_name="Other",
                        role=UserRole.LAWYER, is_active=True, is_verified=True)
    db_session.add(other_lawyer)
    db_session.commit()
    with pytest.raises(NotAuthorized) as exc:
        svc.assign_client_by_email(case.id, client_user.email, other_lawyer)
    assert exc.value.status_code == 403


def test_assign_matches_email_ignoring_case_and_surrounding_spaces(db_session, lawyer, client_user):
    svc = CaseService(db_session)
    case = svc.create(CaseCreate(title="Rana v. Rana", case_type=CaseType.DIVORCE), lawyer)
    messy = f"  {client_user.email.upper()}  "
    case = svc.assign_client_by_email(case.id, messy, lawyer)
    assert case.client_id == client_user.id
