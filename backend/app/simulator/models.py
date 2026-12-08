"""Simulator tables. Users are referenced by id (a string), not by foreign
key, because the users table lives in the main database."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.simulator.db import SimBase


def utcnow() -> datetime:
    """The current time, timezone-aware (UTC), used as the default for every timestamp column."""
    return datetime.now(UTC)


class SimSession(SimBase):
    """One practice session: the scenario or hearing played, its settings, progress and final score."""

    __tablename__ = "sim_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    user_role: Mapped[str] = mapped_column(String(20), nullable=False)       # lawyer | student
    flavour: Mapped[str] = mapped_column(String(20), nullable=False)         # lawyer | student
    scenario_id: Mapped[str] = mapped_column(String(80), nullable=False)
    scenario_title: Mapped[str] = mapped_column(String(200), nullable=False)
    topic: Mapped[str] = mapped_column(String(30), nullable=False)
    language: Mapped[str] = mapped_column(String(2), default="en", nullable=False)         # en | ur
    mode: Mapped[str] = mapped_column(String(30), nullable=False)
    # Two real lawyers at one laptop (oral argument only): Lawyer A for the scenario's own side, Lawyer B for the other.
    hotseat: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(10), default="active", nullable=False)   # active | ended
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    time_limit_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_turns: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    hints_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overall_score: Mapped[float | None] = mapped_column(Float, nullable=True)           # 0-100
    scores: Mapped[dict | None] = mapped_column(JSON, nullable=True)                    # {criterion: 0-10}
    feedback: Mapped[dict | None] = mapped_column(JSON, nullable=True)                  # the report
    # Courtroom hearings (hearing.py): scenario_id is then the hearing id.
    format: Mapped[str] = mapped_column(String(10), default="classic", nullable=False)      # classic | hearing
    side: Mapped[str | None] = mapped_column(String(1), nullable=True)                      # the user's side: a | b
    stage: Mapped[str | None] = mapped_column(String(20), nullable=True)
    strictness: Mapped[str | None] = mapped_column(String(10), nullable=True)               # gentle | standard | strict
    witness_id: Mapped[str | None] = mapped_column(String(20), nullable=True)               # the witness in the box now


class SimCaseBrief(SimBase):
    """The cached hearing brief of a real case (case_brief.py): one per case. Rebuilt only when
    inputs_hash changes (case fields, document text, notes, side, law passages) or on request."""
    __tablename__ = "sim_case_briefs"

    case_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    lawyer_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    my_side: Mapped[str] = mapped_column(String(12), nullable=False)             # petitioner | respondent
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    inputs_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    case_info: Mapped[dict] = mapped_column(JSON, nullable=False)                 # the case fields used
    brief: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class SimTurn(SimBase):
    """One line of a session's transcript, spoken by the user, the AI (in some persona) or the coach."""

    __tablename__ = "sim_turns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    idx: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker: Mapped[str] = mapped_column(String(10), nullable=False)        # user | ai | coach
    participant: Mapped[str | None] = mapped_column(String(1), nullable=True)   # hot-seat: "a" or "b"
    persona: Mapped[str | None] = mapped_column(String(10), nullable=True)  # who the AI line is: judge | counsel | party | witness | client | reader
    character: Mapped[str | None] = mapped_column(String(20), nullable=True)   # hearing: the witness a line belongs to
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
