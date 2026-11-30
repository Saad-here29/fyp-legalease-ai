"""SimulatorService: sessions, turns, coach hints, feedback and progress.

The flow of one turn (docs/PRACTICE_SIMULATOR.md has the full walk-through):

    send_turn
      _owned_session        the session is yours and still active, time not up
      _clean_input          the answer is not empty or too long
      _chat_messages        history as model messages, coach hints left out
      grounding.authorities_for   the knowledge-base hook (returns nothing yet)
      prompts.build_system  fact sheet + persona + language + what the AI already said
      _ask                  ONE model call (a Groq rate limit becomes SimulatorBusy)
      split_speaker         JUDGE: or OPPOSING COUNSEL: tag (oral argument only)
      cap_reply             at most 3 sentences / 60 words (Urdu: 2 / 35)
      commit                user turn and AI turn are saved together

Nothing is saved if the model call fails, so the user can send the same
answer again without a duplicate."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.client import RateLimitedError, get_ai_client
from app.core.config import settings
from app.core.exceptions import AIServiceUnavailable, NotAuthorized, NotFound, ValidationFailed
from app.core.logging import logger
from app.models.enums import UserRole
from app.models.user import User
from app.simulator import catalogue, grounding, prompts, scoring
from app.simulator.errors import (
    FeedbackInvalid,
    SessionActive,
    SessionEnded,
    SimulatorBusy,
    TimeLimitReached,
)
from app.simulator.models import SimSession, SimTurn, utcnow

HINT_LIMIT = 5
COACH_CONTEXT_MESSAGES = 6
COACH_CONTEXT_CHARS = 300
COACH_MAX_TOKENS = 220
TURN_TEMPERATURE = 0.7
SUGGESTED_TURNS = 10
# (max sentences, max words) of one AI turn, by language and by who speaks. The judge and the
# other side's counsel are held to 2 short sentences. A reply is only ever cut at a sentence end.
REPLY_LIMITS = {("en", "talker"): (3, 70), ("ur", "talker"): (2, 40),
                ("en", "bench"): (2, 45), ("ur", "bench"): (2, 40)}


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _iso(dt: datetime | None) -> str | None:
    dt = _aware(dt)
    return dt.isoformat() if dt else None


# ------------------------------------------------------------ reply clean-up

_STAGE = re.compile(r"\*[^*\n]{1,80}\*")
_LABEL = re.compile(r"^\s*(?:[A-Z][\w.'-]*\s){0,3}[A-Z][\w.'-]*:\s+")
_SENTENCE_END = re.compile(r"(?<=[.!?\u06d4\u061f])\s+")      # also the Urdu full stop and question mark
_TERMINAL = re.compile(r"[.!?\u06d4\u061f][\"'\u201d)\]]*$")
# A speaker tag at the start of a reply, or in the middle after the end of a sentence (or a line break).
_TAG = re.compile(r"(?:^|(?<=[.!?\u06d4\u061f\"\u201d])\s*|(?<=\n)\s*)[*_\[]*\s*"
                  r"(JUDGE|OPPOSING\s+COUNSEL|COUNSEL)\s*[*_\]]*\s*[:\uff1a]\s*[*_\]]*\s*", re.I)


def _persona_of(tag: str) -> str:
    return "judge" if tag.upper().startswith("JUDGE") else "counsel"


def split_turns(text: str, default: str) -> list[tuple[str, str]]:
    """The reply as [(persona, text)], one entry per speaker. In oral argument the model starts with
    JUDGE: or OPPOSING COUNSEL:. If a second tag appears inside the reply, the reply is split there:
    a bubble never holds two speakers. Text before the first tag belongs to `default`; neighbouring
    pieces by the same speaker are joined; empty pieces are dropped."""
    text = text or ""
    pieces: list[tuple[str, str]] = []
    pos, persona = 0, default
    for m in _TAG.finditer(text):
        pieces.append((persona, text[pos:m.start()]))
        persona, pos = _persona_of(m.group(1)), m.end()
    pieces.append((persona, text[pos:]))
    out: list[tuple[str, str]] = []
    for who, chunk in pieces:
        chunk = chunk.strip()
        if not chunk:
            continue
        if out and out[-1][0] == who:
            out[-1] = (who, f"{out[-1][1]} {chunk}")
        else:
            out.append((who, chunk))
    return out


def split_speaker(text: str, default: str) -> tuple[str, str]:
    """(persona, text) of the FIRST speaker only. Kept for callers that expect one speaker."""
    turns = split_turns(text, default)
    return turns[0] if turns else (default, "")


def cap_reply(text: str, language: str = "en", persona: str | None = None,
              max_words: int | None = None, max_sentences: int | None = None) -> str:
    """Keep the AI's turn short and spoken: no stage directions or markdown, no leading 'Judge:'
    label, and a limit of sentences and words by language and speaker. The reply is cut ONLY at a
    sentence end: a sentence that was cut off by the token limit is dropped, and a first sentence that
    is longer than the word limit is kept whole rather than cut in the middle."""
    kind = "bench" if persona in ("judge", "counsel") else "talker"
    sent_cap, word_cap = REPLY_LIMITS.get((language, kind), REPLY_LIMITS[("en", "talker")])
    max_sentences = max_sentences or sent_cap
    max_words = max_words or word_cap
    t = (text or "").replace("**", "").replace("__", "").replace("`", "")
    t = _STAGE.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = _LABEL.sub("", t, count=1).strip().strip('"\u201c\u201d').strip()
    if not t:
        return ""
    sentences = _SENTENCE_END.split(t)
    if len(sentences) > 1 and not _TERMINAL.search(sentences[-1]):
        sentences = sentences[:-1]                       # the last one was cut off mid-sentence
    kept, count = [], 0
    for s in sentences[:max_sentences]:
        n = len(s.split())
        if kept and count + n > max_words:
            break
        kept.append(s)
        count += n
    return " ".join(kept)


class SimulatorService:
    def __init__(self, db: Session, user: User) -> None:
        self.db = db
        self.user = user
        if user.role not in (UserRole.LAWYER, UserRole.STUDENT):
            raise NotAuthorized(
                "The Practice Simulator is for law students and lawyers.",
                hint="Sign in with a student or lawyer account.",
            )

    # ------------------------------------------------------------ helpers

    @property
    def flavour(self) -> str:
        return "lawyer" if self.user.role == UserRole.LAWYER else "student"

    def _owned_session(self, session_id: str) -> SimSession:
        sess = self.db.get(SimSession, session_id)
        if sess is None or sess.user_id != str(self.user.id):
            raise NotFound("Session not found.", hint="Start a session from the scenario library.")
        return sess

    def _turns(self, session_id: str) -> list[SimTurn]:
        return list(self.db.scalars(
            select(SimTurn).where(SimTurn.session_id == session_id).order_by(SimTurn.idx)))

    @staticmethod
    def _seconds_left(sess: SimSession) -> int | None:
        if not sess.time_limit_seconds or sess.status != "active":
            return None
        elapsed = (utcnow() - _aware(sess.started_at)).total_seconds()
        return max(0, int(sess.time_limit_seconds - elapsed))

    @staticmethod
    def _turn_view(t: SimTurn) -> dict[str, Any]:
        return {"idx": t.idx, "speaker": t.speaker, "persona": t.persona, "text": t.text,
                "created_at": _iso(t.created_at)}

    def _session_view(self, sess: SimSession, turns: list[SimTurn]) -> dict[str, Any]:
        scenario = catalogue.get(sess.scenario_id)
        return {
            "id": sess.id,
            "status": sess.status,
            "flavour": sess.flavour,
            "language": sess.language,
            "scenario": catalogue.public(scenario),
            "started_at": _iso(sess.started_at),
            "ended_at": _iso(sess.ended_at),
            "time_limit_seconds": sess.time_limit_seconds,
            "seconds_remaining": self._seconds_left(sess),
            "user_turns": sess.user_turns,
            "suggested_turns": SUGGESTED_TURNS,
            "hints_used": sess.hints_used,
            "hint_limit": HINT_LIMIT if sess.flavour == "student" else 0,
            "turns": [self._turn_view(t) for t in turns],
        }

    def _add_turn(self, sess: SimSession, idx: int, speaker: str, text: str,
                  persona: str | None = None) -> SimTurn:
        t = SimTurn(session_id=sess.id, idx=idx, speaker=speaker, text=text, persona=persona)
        self.db.add(t)
        return t

    def _ask(self, history: list[dict], system: str, max_tokens: int, temperature: float) -> str:
        ai = get_ai_client()
        if not getattr(ai, "enabled", True):
            raise SimulatorBusy(message="The AI service is not set up.",
                                hint="Add GROQ_API_KEY to backend/.env and restart the backend.")
        try:
            return ai.chat(history, system=system, max_tokens=max_tokens, reasoning_effort="low",
                           temperature=temperature)
        except RateLimitedError as e:
            raise SimulatorBusy() from e
        except AIServiceUnavailable as e:
            logger.warning(f"Simulator model call failed: {e.message} ({e.hint})")
            raise SimulatorBusy() from e

    @staticmethod
    def _check_language(language: str) -> str:
        if language not in catalogue.LANGUAGES:
            raise ValidationFailed(message="Language must be 'en' or 'ur'.", hint="Choose English or Urdu.")
        return language

    # ------------------------------------------------------------ catalogue

    def list_scenarios(self, topic=None, mode=None, difficulty=None, q=None) -> dict[str, Any]:
        items = catalogue.search(topic, mode, difficulty, q)
        return {
            "items": items,
            "total": len(items),
            "notice": catalogue.notice(),
            "topics": [{"id": t, "label": catalogue.TOPIC_LABELS[t]} for t in catalogue.TOPICS],
            "modes": [{"id": m, "label": catalogue.MODE_LABELS[m]} for m in catalogue.MODES],
            "difficulties": list(catalogue.DIFFICULTIES),
            "languages": [{"id": "en", "label": "English"}, {"id": "ur", "label": "اردو"}],
            "flavour": self.flavour,
        }

    # ------------------------------------------------------------ sessions

    def start_session(self, scenario_id: str, language: str = "en") -> dict[str, Any]:
        language = self._check_language(language)
        scenario = catalogue.get(scenario_id)
        sess = SimSession(
            id=str(uuid.uuid4()),
            user_id=str(self.user.id),
            user_role=self.user.role.value,
            flavour=self.flavour,
            language=language,
            scenario_id=scenario["id"],
            scenario_title=scenario["title"],
            topic=scenario["topic"],
            mode=scenario["mode"],
            difficulty=scenario["difficulty"],
            time_limit_seconds=scenario["time_limit_minutes"] * 60 if self.flavour == "lawyer" else None,
        )
        self.db.add(sess)
        self.db.flush()
        # The AI speaks first, with the scenario's own opening line: no model call yet.
        # In oral argument the judge opens with an attempt at reconciliation.
        self._add_turn(sess, 0, "ai", catalogue.opening_line(scenario, language), scenario["ai_speaker"])
        self.db.commit()
        return self._session_view(sess, self._turns(sess.id))

    def set_language(self, session_id: str, language: str) -> dict[str, Any]:
        sess = self._owned_session(session_id)
        if sess.status != "active":
            raise SessionEnded()
        sess.language = self._check_language(language)
        self.db.commit()
        return self._session_view(sess, self._turns(sess.id))

    def get_session(self, session_id: str) -> dict[str, Any]:
        sess = self._owned_session(session_id)
        return self._session_view(sess, self._turns(sess.id))

    def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.scalars(
            select(SimSession).where(SimSession.user_id == str(self.user.id))
            .order_by(SimSession.started_at.desc()).limit(limit))
        return [{"id": s.id, "scenario_id": s.scenario_id, "title": s.scenario_title, "topic": s.topic,
                 "mode": s.mode, "difficulty": s.difficulty, "language": s.language, "status": s.status,
                 "started_at": _iso(s.started_at), "user_turns": s.user_turns,
                 "overall": s.overall_score} for s in rows]

    # ------------------------------------------------------------ a turn

    def _chat_messages(self, turns: list[SimTurn], new_user_text: str) -> list[dict]:
        msgs = [{"role": "user" if t.speaker == "user" else "assistant", "content": t.text}
                for t in turns if t.speaker in ("user", "ai")]
        msgs.append({"role": "user", "content": new_user_text})
        return msgs

    @staticmethod
    def _older_ai_statements(messages: list[dict], window: int) -> list[str]:
        older = [m["content"] for m in messages[:-window] if m["role"] == "assistant"]
        return [s[:prompts.OLDER_STATEMENT_CHARS] for s in older[-prompts.OLDER_STATEMENTS_MAX:]]

    def send_turn(self, session_id: str, text: str) -> dict[str, Any]:
        sess = self._owned_session(session_id)
        if sess.status != "active":
            raise SessionEnded()
        if self._seconds_left(sess) == 0:
            raise TimeLimitReached()
        if sess.user_turns >= settings.SIMULATOR_MAX_USER_TURNS:
            raise SessionEnded(message="This session reached its turn limit.",
                               hint="End the session to get your feedback.")
        answer = self._clean_input(text)

        scenario = catalogue.get(sess.scenario_id)
        turns = self._turns(sess.id)
        messages = self._chat_messages(turns, answer)
        window = settings.SIMULATOR_HISTORY_MESSAGES
        system = prompts.build_system(
            scenario, sess.flavour, sess.language, sess.user_turns + 1, answer,
            self._older_ai_statements(messages, window),
            grounding.authorities_for(scenario, answer),          # the knowledge-base hook: empty today
        )
        raw = self._ask(messages[-window:], system, settings.SIMULATOR_TURN_MAX_TOKENS, TURN_TEMPERATURE)
        speakers = (split_turns(raw, scenario["ai_speaker"]) if scenario["mode"] == "oral_argument"
                    else [(scenario["ai_speaker"], raw)])
        replies = [(who, cap_reply(body, sess.language, who)) for who, body in speakers]
        replies = [(who, body) for who, body in replies if body]
        if not replies:
            raise SimulatorBusy(message="The reply came back empty.", hint="Send your answer again.")

        next_idx = (turns[-1].idx + 1) if turns else 0
        user_turn = self._add_turn(sess, next_idx, "user", answer)
        ai_turns = [self._add_turn(sess, next_idx + 1 + n, "ai", body, who) for n, (who, body) in enumerate(replies)]
        sess.user_turns += 1
        self.db.commit()
        return {
            "user_turn": self._turn_view(user_turn),
            "ai_turn": self._turn_view(ai_turns[0]),            # the first speaker (kept for older callers)
            "ai_turns": [self._turn_view(t) for t in ai_turns],   # one per speaker, each its own bubble
            "user_turns": sess.user_turns,
            "seconds_remaining": self._seconds_left(sess),
        }

    def _clean_input(self, text: str) -> str:
        answer = re.sub(r"\s+", " ", text or "").strip()
        if not answer:
            raise ValidationFailed(message="Say or type your answer first.", hint="An empty answer was not sent.")
        if len(answer) > settings.SIMULATOR_MAX_INPUT_CHARS:
            raise ValidationFailed(
                message=f"That answer is longer than {settings.SIMULATOR_MAX_INPUT_CHARS} characters.",
                hint="Courtroom answers are short. Split it into two turns.")
        return answer

    # ------------------------------------------------------------ coach hint

    def hint(self, session_id: str) -> dict[str, Any]:
        sess = self._owned_session(session_id)
        if sess.flavour != "student":
            raise NotAuthorized("Coach hints are only in student mode.",
                                hint="Lawyer mode is the realistic version, without hints.")
        if sess.status != "active":
            raise SessionEnded()
        if sess.hints_used >= HINT_LIMIT:
            raise ValidationFailed(message=f"You have used all {HINT_LIMIT} hints for this session.",
                                   hint="Keep going on your own, or end the session for feedback.")
        scenario = catalogue.get(sess.scenario_id)
        turns = self._turns(sess.id)
        recent = [t for t in turns if t.speaker in ("user", "ai")][-COACH_CONTEXT_MESSAGES:]
        context = "\n".join(
            f"{'STUDENT' if t.speaker == 'user' else 'AI'}: {t.text[:COACH_CONTEXT_CHARS]}" for t in recent)
        text = self._ask([{"role": "user", "content": f"Conversation so far:\n{context}\n\nWhat is one hint?"}],
                         prompts.build_coach_system(scenario), COACH_MAX_TOKENS, 0.4)
        hint = re.sub(r"\s+", " ", text).strip()
        if not hint:
            raise SimulatorBusy(message="No hint came back.", hint="Press the hint button again.")
        next_idx = (turns[-1].idx + 1) if turns else 0
        turn = self._add_turn(sess, next_idx, "coach", hint)
        sess.hints_used += 1
        self.db.commit()
        return {"hint": self._turn_view(turn), "hints_used": sess.hints_used, "hint_limit": HINT_LIMIT}

    # ------------------------------------------------------------ end + feedback

    def end_session(self, session_id: str) -> dict[str, Any]:
        sess = self._owned_session(session_id)
        if sess.status == "active":
            sess.status = "ended"
            sess.ended_at = utcnow()
            self.db.commit()
        return self.report(session_id)

    def report(self, session_id: str) -> dict[str, Any]:
        """The stored feedback; made now (one model call) if the session
        ended without it, for instance because the service was busy."""
        sess = self._owned_session(session_id)
        if sess.status == "active":
            raise SessionActive()
        turns = self._turns(sess.id)
        if sess.feedback is None and sess.user_turns > 0:
            self._generate_feedback(sess, turns)
        return self._report_view(sess, turns)

    def _generate_feedback(self, sess: SimSession, turns: list[SimTurn]) -> None:
        scenario = catalogue.get(sess.scenario_id)
        transcript = [(t.speaker, t.text) for t in turns if t.speaker in ("user", "ai")]
        user_texts = [t.text for t in turns if t.speaker == "user"]
        ended = _aware(sess.ended_at) or utcnow()
        duration = int((ended - _aware(sess.started_at)).total_seconds())
        stats = scoring.session_stats(user_texts, sess.hints_used, duration, sess.time_limit_seconds)
        prompt = prompts.build_feedback_prompt(scenario, sess.flavour, sess.language, transcript, stats)

        ai = get_ai_client()
        if not getattr(ai, "enabled", True):
            raise SimulatorBusy(message="The AI service is not set up.",
                                hint="Add GROQ_API_KEY to backend/.env and restart the backend.")
        try:
            raw = ai.complete_json(prompt, prompts.FEEDBACK_SYSTEM,
                                   max_tokens=settings.SIMULATOR_FEEDBACK_MAX_TOKENS,
                                   temperature=0.2, reasoning_effort="low")
        except RateLimitedError as e:
            raise SimulatorBusy() from e
        except AIServiceUnavailable as e:
            logger.warning(f"Simulator feedback call failed: {e.message} ({e.hint})")
            raise SimulatorBusy() from e

        try:
            body = scoring.normalise(scoring.parse_json(raw), user_texts)
        except FeedbackInvalid:
            logger.warning(f"Simulator feedback could not be read: {raw[:200]!r}")
            raise
        report = {**body, "stats": stats, "disclaimer": scoring.DISCLAIMER,
                  "generated_by": "an AI language model (Groq), from a fixed rubric",
                  "feedback_language": "English",
                  "generated_at": _iso(utcnow())}
        sess.feedback = report
        sess.overall_score = report["overall"]
        sess.scores = {k: v["score"] for k, v in report["criteria"].items()}
        self.db.commit()

    def _report_view(self, sess: SimSession, turns: list[SimTurn]) -> dict[str, Any]:
        view = self._session_view(sess, turns)
        scenario = catalogue.get(sess.scenario_id)
        return {
            "session": {k: view[k] for k in ("id", "status", "flavour", "language", "started_at", "ended_at",
                                              "user_turns", "hints_used", "time_limit_seconds")},
            "scenario": view["scenario"],
            "expected": catalogue.reveal(scenario),      # the marker's guide, shown only after the session
            "report": sess.feedback,
            "note": None if sess.feedback else "No answers were given, so there is nothing to score.",
            "disclaimer": scoring.DISCLAIMER,
            "transcript": [self._turn_view(t) for t in turns if t.speaker != "coach"],
        }

    # ------------------------------------------------------------ progress

    def progress(self, student_id: str) -> dict[str, Any]:
        if str(student_id) != str(self.user.id):
            raise NotAuthorized("You can only see your own progress.",
                                hint="Open your own progress page.")
        rows = self.db.scalars(
            select(SimSession).where(SimSession.user_id == str(self.user.id), SimSession.status == "ended",
                                     SimSession.user_turns > 0).order_by(SimSession.ended_at))
        sessions = []
        for s in rows:
            ended = _aware(s.ended_at)
            sessions.append({
                "id": s.id, "scenario_id": s.scenario_id, "title": s.scenario_title, "topic": s.topic,
                "mode": s.mode, "difficulty": s.difficulty, "ended_at": _iso(ended),
                "overall": s.overall_score, "scores": s.scores, "user_turns": s.user_turns,
                "hints_used": s.hints_used,
                "seconds": int((ended - _aware(s.started_at)).total_seconds()) if ended else 0,
            })
        out = scoring.progress(sessions, len(catalogue.all_scenarios()))
        out["user_id"] = str(self.user.id)
        out["flavour"] = self.flavour
        return out
