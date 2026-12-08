"""Shared hearing date/time/venue formatting — used by CaseService (audit log,
timeline) and NotificationService (notification text, reminder dedupe) alike,
kept in its own module so neither service has to import the other."""

from __future__ import annotations

from datetime import datetime

from app.models.case import Case


def show_time(t) -> str | None:
    """Format a time value as 'HH:MM', or None if not set."""
    return t.strftime("%H:%M") if t else None


def hearing_snapshot(case: Case) -> dict:
    """Case's current hearing date/time/venue as a dict, for audit old/new_values."""
    return {
        "next_hearing_date": case.next_hearing_date.isoformat() if case.next_hearing_date else None,
        "next_hearing_time": show_time(case.next_hearing_time),
        "hearing_venue": case.hearing_venue,
    }


def hearing_phrase(date_str: str | None, time_str: str | None, venue: str | None) -> str | None:
    """'12 Dec 2026 at 10:30, Lahore Family Court, Room 4' from stored values."""
    if not date_str:
        return None
    out = datetime.fromisoformat(date_str).strftime("%d %b %Y")
    if time_str:
        out += f" at {time_str}"
    if venue:
        out += f", {venue}"
    return out
