"""Case management request/response schemas."""

import unicodedata
import uuid
from datetime import date, datetime, time

from pydantic import EmailStr, Field, field_validator, model_validator

from app.models.enums import CaseStatus, CaseType
from app.schemas.common import APIModel


def _clean_venue(v: str | None) -> str | None:
    """Trimmed (str_strip_whitespace already did the edges), control
    characters removed from anywhere in the string; an empty or
    all-control-character result becomes "not set" rather than "". """
    if v is None:
        return None
    v = "".join(c for c in v if unicodedata.category(c) != "Cc").strip()
    return v or None


class CaseCreate(APIModel):
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    case_type: CaseType
    court_code: str | None = Field(default=None, max_length=60)
    filing_date: date | None = None
    case_number: str | None = Field(default=None, max_length=64)
    petitioner: str | None = Field(default=None, max_length=200)
    respondent: str | None = Field(default=None, max_length=200)
    next_hearing_date: date | None = None
    next_hearing_time: time | None = None
    hearing_venue: str | None = Field(default=None, max_length=200)
    # Either client_id (existing user) OR client_email (lookup by email).
    # If client_email points to a registered CLIENT, they auto-see this case.
    client_id: uuid.UUID | None = None
    client_email: EmailStr | None = None

    _clean_hearing_venue = field_validator("hearing_venue")(_clean_venue)

    @model_validator(mode="after")
    def _time_or_venue_need_a_date(self):
        if self.next_hearing_date is None and (self.next_hearing_time is not None or self.hearing_venue):
            raise ValueError("A hearing time or venue needs a hearing date.")
        return self


class CaseDetailsUpdate(APIModel):
    """PATCH /cases/{id}: only the fields sent are changed; send null to clear one.
    Send expected_updated_at (the case's updated_at as last loaded) to get a
    409 instead of silently overwriting someone else's more recent edit.
    Whether a time/venue needs a hearing date is checked in CaseService,
    since a partial update must weigh the case's existing date too."""
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    court_code: str | None = Field(default=None, max_length=60)
    filing_date: date | None = None
    case_number: str | None = Field(default=None, max_length=64)
    petitioner: str | None = Field(default=None, max_length=200)
    respondent: str | None = Field(default=None, max_length=200)
    next_hearing_date: date | None = None
    next_hearing_time: time | None = None
    hearing_venue: str | None = Field(default=None, max_length=200)
    expected_updated_at: datetime | None = None

    _clean_hearing_venue = field_validator("hearing_venue")(_clean_venue)


class CaseStatusUpdate(APIModel):
    status: CaseStatus


class CaseAssignClientByEmail(APIModel):
    client_email: EmailStr


class CaseRead(APIModel):
    id: uuid.UUID
    title: str
    description: str | None
    case_type: CaseType
    status: CaseStatus
    court_code: str | None
    filing_date: date | None
    case_number: str | None = None
    petitioner: str | None = None
    respondent: str | None = None
    next_hearing_date: date | None = None
    next_hearing_time: time | None = None
    hearing_venue: str | None = None
    assigned_lawyer_id: uuid.UUID | None
    client_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CaseTimelineEntry(APIModel):
    timestamp: datetime
    kind: str  # CREATED / STATUS / CLIENT_ASSIGNED / DOCUMENT / NOTE / HEARING / DETAILS
    title: str
    description: str | None = None
    actor_name: str | None = None


class CaseDetail(CaseRead):
    """Single-case view with denormalised lawyer + client + counts."""

    lawyer_name: str | None = None
    lawyer_email: EmailStr | None = None
    client_name: str | None = None
    client_email: EmailStr | None = None
    document_count: int = 0
