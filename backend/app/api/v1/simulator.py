"""Practice Simulator router: /simulator/* (and /students/{id}/progress).

FR-PS-01 scenario catalogue, FR-PS-02 dialogue, FR-PS-03 rubric feedback,
FR-PS-04 progress. Lawyers and students only. The business rules are in
app/simulator/service.py; sessions and turns live in the simulator's own
SQLite database (app/simulator/db.py)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.ai import prompt_guard
from app.core.exceptions import NotAuthorized, NotFound, ValidationFailed
from app.core.rate_limit import limit
from app.db.session import get_db
from app.middlewares.auth import CurrentUser
from app.models.case import Case
from app.models.document import Document
from app.models.enums import UserRole
from app.models.user import User
from app.simulator import case_brief, stt, tts
from app.simulator.db import get_sim_db
from app.simulator.service import SimulatorService

router = APIRouter()
students_router = APIRouter()


def _sim_user(user: CurrentUser, request_db: Session = Depends(get_db)) -> User:
    # The sign-in lookup left a main-database transaction open. Close it now: none may
    # stay open across a model call (the Supabase pooler kills idle ones). The loaded
    # user stays readable.
    request_db.close()
    return user


SimUser = Annotated[User, Depends(_sim_user)]
SimDb = Annotated[Session, Depends(get_sim_db)]


class StartSessionRequest(BaseModel):
    """Request body to start a scenario-based practice session."""

    scenario_id: str = Field(min_length=1, max_length=80)
    language: Literal["en", "ur"] = "en"
    hotseat: bool = False          # two real lawyers at one laptop (hearing scenarios only)


class StartHearingRequest(BaseModel):
    """Request body to start a courtroom hearing from a mock case."""

    hearing_id: str = Field(min_length=1, max_length=80)
    side: Literal["a", "b"]
    stage: Literal["called", "my_response", "witnesses", "final_arguments"] = "called"
    witness_id: str | None = Field(None, max_length=20)
    strictness: Literal["gentle", "standard", "strict"] | None = None
    language: Literal["en", "ur"] = "en"


class StageRequest(BaseModel):
    """Request body to advance a running hearing to a new stage."""

    stage: Literal["witnesses", "final_arguments", "order"]
    witness_id: str | None = Field(None, max_length=20)


class TTSRequest(BaseModel):
    """Request body to synthesize speech audio for a line of dialogue."""

    text: str = Field(min_length=1, max_length=2000)
    language: Literal["en", "ur"] = "en"
    role: Literal["judge", "reader", "counsel", "opposing_party", "witness", "client"]
    gender: Literal["f", "m"] = "m"


class LanguageRequest(BaseModel):
    """Request body to switch a running session's language."""

    language: Literal["en", "ur"]


class TurnRequest(BaseModel):
    """Request body for a user's turn (spoken/typed answer) in a practice session."""

    # Longer text is refused by the service with a friendly message; this only
    # protects the server from a huge body.
    text: str = Field(max_length=20_000)
    participant: Literal["a", "b"] | None = None        # two-lawyer mode: who is speaking


class CaseBriefRequest(BaseModel):
    """Request body to build a hearing brief from one of the lawyer's real cases."""

    case_id: uuid.UUID
    my_side: Literal["petitioner", "respondent"] = "petitioner"
    notes: str = Field("", max_length=case_brief.MAX_NOTES_CHARS)
    refresh: bool = False


class CaseHearingRequest(BaseModel):
    """Request body to start a courtroom hearing from a real case's brief."""

    stage: Literal["called", "my_response", "witnesses", "final_arguments"] = "called"
    witness_id: str | None = Field(None, max_length=20)
    strictness: Literal["gentle", "standard", "strict"] | None = None
    language: Literal["en", "ur"] = "en"


def _case_input(case_id: uuid.UUID, user: User, request_db: Session) -> case_brief.CaseInput:
    """The case as plain data, for its ASSIGNED lawyer only. Anyone else: 403 (not a lawyer) or 404
    (a lawyer, but not this case's), so a case id reveals nothing. The main-database session is
    closed before any model call."""
    try:
        if user.role != UserRole.LAWYER:
            raise NotAuthorized("Practising a real case is for the case's assigned lawyer.",
                                hint="Students can use the ready-made scenarios.")
        case = request_db.get(Case, case_id)
        if case is None or case.assigned_lawyer_id != user.id:
            raise NotFound("Case not found.", hint="Open one of your own cases.")
        docs = (request_db.query(Document).filter(Document.case_id == case.id)
                .order_by(Document.created_at).all())
        return case_brief.CaseInput(
            case_id=str(case.id), title=case.title, case_type=getattr(case.case_type, "value", str(case.case_type)),
            description=case.description or "", case_number=case.case_number or "", court=case.court_code or "",
            petitioner=case.petitioner or "", respondent=case.respondent or "",
            filing_date=case.filing_date.isoformat() if case.filing_date else "",
            next_hearing_date=case.next_hearing_date.isoformat() if case.next_hearing_date else "",
            status=getattr(case.status, "value", str(case.status)),
            documents=[{"id": str(d.id), "file_name": d.file_name, "text": d.extracted_text or ""} for d in docs],
        )
    finally:
        request_db.close()


@router.post("/case-briefs", summary="Hearing brief from one of my real family cases (assigned lawyer only); cached",
             dependencies=[limit("ai")])
def build_case_brief(payload: CaseBriefRequest, user: CurrentUser, sim_db: SimDb, request_db: Session = Depends(get_db)):
    """Build (and cache) a hearing brief from one of the lawyer's real family cases."""
    prompt_guard.check_user_input(payload.notes, "notes")
    c = _case_input(payload.case_id, user, request_db)
    return SimulatorService(sim_db, user).build_case_brief(c, payload.my_side, payload.notes, payload.refresh)


@router.get("/case-briefs/{case_id}", summary="The cached hearing brief of my case, with the missing-documents list")
def get_case_brief(case_id: uuid.UUID, user: CurrentUser, sim_db: SimDb, request_db: Session = Depends(get_db)):
    """Return the cached hearing brief for the lawyer's case, with its missing-documents list."""
    c = _case_input(case_id, user, request_db)
    return SimulatorService(sim_db, user).get_case_brief(c)


@router.post("/case-briefs/{case_id}/start", status_code=status.HTTP_201_CREATED,
             summary="Start the courtroom hearing from my case's brief", dependencies=[limit("ai")])
def start_case_hearing(case_id: uuid.UUID, payload: CaseHearingRequest, user: CurrentUser, sim_db: SimDb,
                       request_db: Session = Depends(get_db)):
    """Start a courtroom hearing built from the lawyer's own case brief."""
    c = _case_input(case_id, user, request_db)
    return SimulatorService(sim_db, user).start_case_hearing(
        c, payload.stage, payload.witness_id, payload.strictness, payload.language)


@router.get("/scenarios", summary="Family-law scenario catalogue (FR-PS-01), filterable. Mock data: fact sheets never leave the server")
def list_scenarios(
    user: SimUser, sim_db: SimDb,
    topic: str | None = Query(None), mode: str | None = Query(None),
    difficulty: str | None = Query(None), q: str | None = Query(None, max_length=100),
):
    """List the family-law practice scenario catalogue, filterable by topic, mode, difficulty and keyword."""
    return SimulatorService(sim_db, user).list_scenarios(topic, mode, difficulty, q)


@router.get("/cases", summary="My cases: MOCK cases to prepare a hearing for (real sources are plugged in later)")
def my_cases(user: SimUser, sim_db: SimDb):
    """List the current user's mock cases available to prepare a hearing for."""
    return SimulatorService(sim_db, user).list_cases()


@router.post("/hearings/sessions", status_code=status.HTTP_201_CREATED,
             summary="Start a courtroom hearing: pick the case, your side, the stage, the judge's strictness", dependencies=[limit("ai")])
def start_hearing(payload: StartHearingRequest, user: SimUser, sim_db: SimDb):
    """Start a courtroom hearing: pick the mock case, side, stage and the judge's strictness."""
    return SimulatorService(sim_db, user).start_hearing(
        payload.hearing_id, payload.side, payload.stage, payload.witness_id, payload.strictness, payload.language)


@router.post("/sessions/{session_id}/stage", summary="Move a hearing on: a witness, final arguments, or the judge's order", dependencies=[limit("ai")])
def advance_stage(session_id: uuid.UUID, payload: StageRequest, user: SimUser, sim_db: SimDb):
    """Move a hearing on to a witness, final arguments, or the judge's order."""
    return SimulatorService(sim_db, user).advance_stage(str(session_id), payload.stage, payload.witness_id)


@router.post("/sessions", status_code=status.HTTP_201_CREATED, summary="Start a practice session", dependencies=[limit("ai")])
def start_session(payload: StartSessionRequest, user: SimUser, sim_db: SimDb):
    """Start a scenario-based practice session."""
    return SimulatorService(sim_db, user).start_session(payload.scenario_id, payload.language, payload.hotseat)


@router.get("/sessions", summary="My recent sessions")
def list_sessions(user: SimUser, sim_db: SimDb):
    """List the current user's recent practice sessions."""
    return SimulatorService(sim_db, user).list_sessions()


@router.get("/sessions/{session_id}", summary="One session with its transcript (resume)")
def get_session(session_id: uuid.UUID, user: SimUser, sim_db: SimDb):
    """Return one practice session with its transcript, to resume it."""
    return SimulatorService(sim_db, user).get_session(str(session_id))


@router.patch("/sessions/{session_id}/language", summary="Switch a running session between English and Urdu")
def set_language(session_id: uuid.UUID, payload: LanguageRequest, user: SimUser, sim_db: SimDb):
    """Switch a running session between English and Urdu."""
    return SimulatorService(sim_db, user).set_language(str(session_id), payload.language)


@router.post("/sessions/{session_id}/turns", summary="Send your answer; get the AI's reply (FR-PS-02)", dependencies=[limit("ai")])
def send_turn(session_id: uuid.UUID, payload: TurnRequest, user: SimUser, sim_db: SimDb):
    """Send the user's answer in a practice session and get the AI's reply."""
    prompt_guard.check_user_input(payload.text, "simulator answer")
    return SimulatorService(sim_db, user).send_turn(str(session_id), payload.text, payload.participant)


@router.post("/sessions/{session_id}/hint", summary="Coach hint (student mode only)", dependencies=[limit("ai")])
def coach_hint(session_id: uuid.UUID, user: SimUser, sim_db: SimDb):
    """Return a coach hint for the running session (student mode only)."""
    return SimulatorService(sim_db, user).hint(str(session_id))


@router.post("/sessions/{session_id}/end", summary="End the session and get the feedback report (FR-PS-03)", dependencies=[limit("ai")])
def end_session(session_id: uuid.UUID, user: SimUser, sim_db: SimDb):
    """End the practice session and generate its feedback report."""
    return SimulatorService(sim_db, user).end_session(str(session_id))


@router.get("/sessions/{session_id}/report", summary="The feedback report of an ended session")
def session_report(session_id: uuid.UUID, user: SimUser, sim_db: SimDb):
    """Return the feedback report of an ended session."""
    return SimulatorService(sim_db, user).report(str(session_id))


@router.post("/tts", summary="Speak a line: mp3 audio in the voice of a role (server-side edge-tts, cached)",
             responses={200: {"content": {"audio/mpeg": {}}}})
async def speak(payload: TTSRequest, user: SimUser):
    """Synthesize an mp3 recording of a line of dialogue in the voice of a role."""
    # Needs a signed-in student or lawyer, like every simulator route.
    SimulatorService.require_participant(user)
    try:
        audio, voice, hit = await tts.synthesize(payload.text, payload.language, payload.role, payload.gender)
    except ValueError as e:
        raise ValidationFailed(message="There is nothing to say.", hint=str(e)) from e
    return Response(content=audio, media_type="audio/mpeg", headers={
        "X-TTS-Voice": voice.name, "X-TTS-Cache": "hit" if hit else "miss", "Cache-Control": "private, max-age=3600"})


@router.post("/transcribe", summary="Speech to text: Whisper large-v3 on Groq, Urdu with the legal glossary (second speech path)", dependencies=[limit("ai")])
def transcribe(user: SimUser, file: UploadFile = File(...), language: Literal["en", "ur"] = Form("ur"),
               correct: bool = Form(True)):
    """Transcribe an uploaded speech recording to text, optionally correcting Urdu legal terms."""
    SimulatorService.require_participant(user)
    audio = file.file.read(stt.MAX_BYTES + 1)
    return stt.transcribe(audio, file.filename or "speech.webm", language, correct)


@router.get("/progress", summary="My progress across sessions (FR-PS-04)")
def my_progress(user: SimUser, sim_db: SimDb):
    """Return the current user's progress across practice sessions."""
    return SimulatorService(sim_db, user).progress(str(user.id))


@router.get("/students/{student_id}/progress", summary="Progress of one student (yourself only)")
def student_progress(student_id: uuid.UUID, user: SimUser, sim_db: SimDb):
    """Return the practice progress of one student (yourself only)."""
    return SimulatorService(sim_db, user).progress(str(student_id))


@students_router.get("/{student_id}/progress", summary="Progress at /students/{id}/progress, as FR-PS-04 words it")
def student_progress_alias(student_id: uuid.UUID, user: SimUser, sim_db: SimDb):
    """Return the practice progress of one student, at the /students/{id}/progress path."""
    return SimulatorService(sim_db, user).progress(str(student_id))

