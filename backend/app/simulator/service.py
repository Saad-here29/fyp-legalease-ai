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
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import prompt_guard
from app.ai.client import RateLimitedError, get_ai_client
from app.core.config import settings
from app.core.exceptions import AIServiceUnavailable, NotAuthorized, NotFound, ValidationFailed
from app.core.logging import logger
from app.models.enums import UserRole
from app.models.user import User
from app.simulator import case_brief, catalogue, glossary_ur, grounding, hearing, prompts, scoring
from app.simulator.errors import (
    FeedbackInvalid,
    SessionActive,
    SessionEnded,
    SimulatorBusy,
    TimeLimitReached,
)
from app.simulator.models import SimCaseBrief, SimSession, SimTurn, utcnow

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
# A reply that hit SIMULATOR_TURN_MAX_TOKENS (reasoning tokens count against that cap too) is
# retried once with this much more room, before any speaker is ever dropped silently.
RETRY_MAX_TOKENS_MULTIPLIER = 2
# A short, in-character line used (and logged) ONLY when a speaker's segment was non-empty
# before cap_reply but came back empty after it — i.e. the model started that speaker's line
# and it was cut short even after the retry above. Never used for a speaker the model never
# tagged in the first place (that is by design — see hearing.TAG_LINE).
FALLBACK_LINE = {
    ("en", "judge"): "Let the record note the court's point; continue, counsel.",
    ("ur", "judge"): "عدالت کا نکتہ ریکارڈ پر رہے؛ وکیل صاحب، جاری رکھیں۔",
    ("en", "counsel"): "Your Honour, may counsel have a moment to put that more precisely?",
    ("ur", "counsel"): "جناب عالی، مجھے یہ نکتہ واضح کرنے کے لیے ایک لمحہ دیں؟",
    ("en", "party"): "I do want to answer that — may I have a moment?",
    ("ur", "party"): "میں جواب دینا چاہتا ہوں — مجھے ایک لمحہ دیں؟",
    ("en", "witness"): "May I have a moment? I want to answer carefully.",
    ("ur", "witness"): "مجھے ایک لمحہ دیں، میں احتیاط سے جواب دینا چاہتا ہوں۔",
}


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
# The same for Urdu: one to three Urdu words and a colon at the start ("جج: ..."), followed by at least three more
# words. The lookahead keeps a reply whose colon comes late in a long sentence intact.
_LABEL_UR = re.compile(r"^\s*(?:[\u0600-\u06FF]+\s+){0,2}[\u0600-\u06FF]+\s*[:\uff1a]\s+(?=\S+(?:\s+\S+){2,})")
# A sentence end glued to the next sentence with no space (a model slip): letter, end mark, capital or Urdu letter.
_RUN_ON = re.compile(r"((?<=[a-z؀-ۿ])[.!?۔؟])(?=[A-Z؀-ۿ])")
_SENTENCE_END = re.compile(r"(?<=[.!?\u06d4\u061f])\s+")      # also the Urdu full stop and question mark
_TERMINAL = re.compile(r"[.!?\u06d4\u061f][\"'\u201d)\]]*$")
# A speaker tag at the start of a reply, or in the middle after the end of a sentence (or a line break).
_TAG = re.compile(r"(?:^|(?<=[.!?\u06d4\u061f\"\u201d])\s*|(?<=\n)\s*)[*_\[]*\s*"
                  r"(JUDGE|OPPOSING\s+COUNSEL|OPPOSING\s+PARTY|COUNSEL|جج|جسٹس|منصف|فریق\s+مخالف|مخالف\s+فریق|مخالف\s+وکیل|وکیل\s+مخالف|وکیل)"
                  r"\s*[*_\]]*\s*[:\uff1a]\s*[*_\]]*\s*", re.I)
_JUDGE_TAGS = ("JUDGE", "جج", "جسٹس", "منصف")


def _persona_of(tag: str) -> str:
    t = re.sub(r"\s+", " ", tag.upper())
    if t in _JUDGE_TAGS:
        return "judge"
    return "party" if ("PARTY" in t or "فریق" in t) else "counsel"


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
    t = _RUN_ON.sub(lambda m: m.group(1) + " ", t)                      # "care.The father" -> "care. The father"
    t = re.sub(r"\s+", " ", t).strip()
    t = _LABEL.sub("", t, count=1)
    t = _LABEL_UR.sub("", t, count=1).strip().strip('"\u201c\u201d').strip()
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
    """All Practice Simulator operations for one request: scenario/hearing catalogue, sessions,
    turns, hints, scoring and the real-case brief flow. Bound to one db session and one user."""

    @staticmethod
    def require_participant(user: User) -> None:
        """Raises NotAuthorized unless `user` is a lawyer or a student (the only simulator roles)."""
        if user.role not in (UserRole.LAWYER, UserRole.STUDENT):
            raise NotAuthorized(
                "The Practice Simulator is for law students and lawyers.",
                hint="Sign in with a student or lawyer account.",
            )

    def __init__(self, db: Session, user: User) -> None:
        self.db = db
        self.user = user
        self.require_participant(user)

    # ------------------------------------------------------------ helpers

    @property
    def flavour(self) -> str:
        """"lawyer" or "student", from the signed-in user's role; picks the prompt style and strictness."""
        return "lawyer" if self.user.role == UserRole.LAWYER else "student"

    def _owned_session(self, session_id: str) -> SimSession:
        sess = self.db.get(SimSession, session_id)
        if sess is None or sess.user_id != str(self.user.id):
            raise NotFound("Session not found.", hint="Start a session from the scenario library.")
        if sess.format == "hearing" and case_brief.is_case_hearing(sess.scenario_id):
            self._load_case_hearing(sess.scenario_id.removeprefix("case-"))
        return sess

    def _load_case_hearing(self, case_id: str) -> dict[str, Any]:
        """Put a real case's hearing (from its cached brief) in hearing.py's registry. NotFound if no brief."""
        row = self.db.get(SimCaseBrief, case_id)
        if row is None:
            raise NotFound("This case has no hearing brief yet.", hint="Build the brief first.")
        h = case_brief.to_hearing(row.case_info, row.brief, row.my_side)
        hearing.register(h)
        return h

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
    def _turn_view(t: SimTurn, sess: SimSession | None = None) -> dict[str, Any]:
        view = {"idx": t.idx, "speaker": t.speaker, "persona": t.persona, "participant": t.participant,
                "text": t.text, "created_at": _iso(t.created_at), "character": t.character,
                "name": None, "gender": None}
        if sess is not None and sess.format == "hearing" and t.speaker == "ai":
            view["name"], view["gender"] = SimulatorService._who(sess, t)
        return view

    @staticmethod
    def _who(sess: SimSession, t: SimTurn) -> tuple[str | None, str | None]:
        """(name on the plate, gender for the voice) of an AI line in a hearing."""
        c = hearing.cast(hearing.get(sess.scenario_id), sess.side)
        if t.persona == "judge":
            return c["judge"]["name"], c["judge"]["gender"]
        if t.persona == "reader":
            return c["reader"]["name"], c["reader"]["gender"]
        if t.persona == "counsel":
            return c["opposing_counsel"]["name"], c["opposing_counsel"]["gender"]
        if t.persona == "party":
            return c["opposing_party"]["name"], c["opposing_party"]["gender"]
        for w in c["witnesses"]:
            if w["id"] == t.character:
                return w["name"], w["gender"]
        return None, None

    def _scenario(self, sess: SimSession) -> dict[str, Any]:
        """The scenario of a session: a catalogue scenario, or a hearing seen from the user's side."""
        if sess.format == "hearing":
            return hearing.as_scenario(hearing.get(sess.scenario_id), sess.side)
        return catalogue.get(sess.scenario_id)

    def _hearing_view(self, sess: SimSession) -> dict[str, Any]:
        h = hearing.get(sess.scenario_id)
        return {
            "id": h["id"], "caption": h["caption"], "case_no": h["case_no"], "court": h["court"],
            "side": sess.side, "stage": sess.stage, "strictness": sess.strictness, "witness_id": sess.witness_id,
            "stages": [{"id": st, "label": hearing.STAGE_LABELS[st]} for st in hearing.STAGES],
            "cast": hearing.cast(h, sess.side), "brief": hearing.brief(h, sess.side),
        }

    def _session_view(self, sess: SimSession, turns: list[SimTurn]) -> dict[str, Any]:
        is_hearing = sess.format == "hearing"
        scenario = None if is_hearing else catalogue.get(sess.scenario_id)
        return {
            "id": sess.id,
            "status": sess.status,
            "flavour": sess.flavour,
            "language": sess.language,
            "hotseat": sess.hotseat,
            "format": sess.format,
            "hearing": self._hearing_view(sess) if is_hearing else None,
            "participants": self._participants(scenario) if sess.hotseat else None,
            "scenario": (hearing.public_scenario(hearing.get(sess.scenario_id), sess.side, sess.language)
                         if is_hearing else catalogue.public(scenario)),
            "started_at": _iso(sess.started_at),
            "ended_at": _iso(sess.ended_at),
            "time_limit_seconds": sess.time_limit_seconds,
            "seconds_remaining": self._seconds_left(sess),
            "user_turns": sess.user_turns,
            "suggested_turns": SUGGESTED_TURNS,
            "hints_used": sess.hints_used,
            "hint_limit": HINT_LIMIT if sess.flavour == "student" else 0,
            "turns": [self._turn_view(t, sess) for t in turns],
        }

    @staticmethod
    def _participants(scenario: dict[str, Any]) -> list[dict[str, str]]:
        return [{"id": "a", "label": "Lawyer A", "role": scenario["user_role"]},
                {"id": "b", "label": "Lawyer B", "role": scenario["opposing_role"]}]

    def _add_turn(self, sess: SimSession, idx: int, speaker: str, text: str,
                  persona: str | None = None, participant: str | None = None,
                  character: str | None = None) -> SimTurn:
        t = SimTurn(session_id=sess.id, idx=idx, speaker=speaker, text=text, persona=persona,
                    participant=participant, character=character)
        self.db.add(t)
        return t

    def _ask(self, history: list[dict], system: str, max_tokens: int, temperature: float) -> str:
        ai = get_ai_client()
        if not getattr(ai, "enabled", True):
            raise SimulatorBusy(message="The AI service is not set up.",
                                hint="Add GROQ_API_KEY to backend/.env and restart the backend.")
        started = time.monotonic()
        try:
            return ai.chat(history, system=system, max_tokens=max_tokens, reasoning_effort="low",
                           temperature=temperature)
        except RateLimitedError as e:
            logger.warning(f"Simulator model call rate-limited after {time.monotonic() - started:.2f}s")
            raise SimulatorBusy(
                message="The AI is rate-limited right now.",
                hint=f"This clears in about {int(e.retry_after)} seconds — send your answer again then."
                if e.retry_after else "This clears within a minute or two — send your answer again shortly.",
            ) from e
        except AIServiceUnavailable as e:
            logger.warning(f"Simulator model call failed: {e.message} ({e.hint})")
            if "rate limit" in (e.hint or "").lower():
                raise SimulatorBusy(
                    message="The AI is rate-limited right now.",
                    hint="This clears within a minute or two — send your answer again shortly.",
                ) from e
            raise SimulatorBusy() from e
        finally:
            logger.info(f"Simulator model call: {time.monotonic() - started:.2f}s")

    def _ask_with_retry(self, history: list[dict], system: str, max_tokens: int, temperature: float) -> str:
        """One model call; if the reply looks cut off (hit max_tokens mid-sentence, reasoning
        tokens included) or is blank, retry once with a larger cap before any speaker goes
        silent over it. Still "low" reasoning effort — see _ask."""
        raw = self._ask(history, system, max_tokens, temperature)
        if not raw.strip() or not _TERMINAL.search(raw.strip()):
            logger.warning("Simulator reply looked cut short or empty; retrying once with a larger token cap.")
            raw = self._ask(history, system, max_tokens * RETRY_MAX_TOKENS_MULTIPLIER, temperature)
        return raw

    @staticmethod
    def _build_replies(language: str, speakers: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """[(persona, text)] ready to save: cap_reply applied to each speaker's chunk, and a
        short fallback line used (with a warning logged) when a speaker's chunk was non-empty
        before capping but came back empty after it — the model started that speaker's line and
        it was cut short even after the retry in _ask_with_retry. A speaker the model never
        tagged at all still produces no entry, same as before."""
        out = []
        for who, chunk in speakers:
            body = cap_reply(chunk, language, who)
            if not body and chunk.strip():
                body = FALLBACK_LINE.get((language, who), FALLBACK_LINE[("en", who)])
                logger.warning(f"Simulator: {who}'s reply was cut short even after a retry; used a fallback line.")
            out.append((who, body))
        return [(who, body) for who, body in out if body]

    @staticmethod
    def _glossary(language: str, text: str = "") -> str:
        """The legal-term line for the judge's and counsel's prompts (Urdu sessions only)."""
        return glossary_ur.prompt_terms(text) if language == "ur" else ""

    @staticmethod
    def _check_language(language: str) -> str:
        if language not in catalogue.LANGUAGES:
            raise ValidationFailed(message="Language must be 'en' or 'ur'.", hint="Choose English or Urdu.")
        return language

    # ------------------------------------------------------------ catalogue

    def list_scenarios(self, topic=None, mode=None, difficulty=None, q=None) -> dict[str, Any]:
        """The scenario library view: matching scenarios plus the filter options for the picker screen."""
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

    def start_session(self, scenario_id: str, language: str = "en", hotseat: bool = False) -> dict[str, Any]:
        """Creates a new session for a catalogue scenario and saves its scripted opening line.
        Raises ValidationFailed if hotseat is requested on a non-oral-argument scenario."""
        language = self._check_language(language)
        scenario = catalogue.get(scenario_id)
        if hotseat and scenario["mode"] != "oral_argument":
            raise ValidationFailed(message="Two-lawyer mode needs a hearing scenario.",
                                   hint="Pick a scenario in the mode 'Oral argument before a judge'.")
        sess = SimSession(
            id=str(uuid.uuid4()),
            user_id=str(self.user.id),
            user_role=self.user.role.value,
            flavour=self.flavour,
            language=language,
            hotseat=hotseat,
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
        opening = catalogue.opening_line(scenario, language)
        if hotseat:
            opening = prompts.HOTSEAT_OPENING[language] + opening
        self._add_turn(sess, 0, "ai", opening, scenario["ai_speaker"])
        self.db.commit()
        return self._session_view(sess, self._turns(sess.id))

    def set_language(self, session_id: str, language: str) -> dict[str, Any]:
        """Changes an active session's language. Raises SessionEnded if the session already ended."""
        sess = self._owned_session(session_id)
        if sess.status != "active":
            raise SessionEnded()
        sess.language = self._check_language(language)
        self.db.commit()
        return self._session_view(sess, self._turns(sess.id))

    def get_session(self, session_id: str) -> dict[str, Any]:
        """The full view of one of the current user's sessions. Raises NotFound if not owned/found."""
        sess = self._owned_session(session_id)
        return self._session_view(sess, self._turns(sess.id))

    def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        """The current user's most recent sessions (newest first, at most `limit`), as summary rows."""
        rows = self.db.scalars(
            select(SimSession).where(SimSession.user_id == str(self.user.id))
            .order_by(SimSession.started_at.desc()).limit(limit))
        return [{"id": s.id, "scenario_id": s.scenario_id, "title": s.scenario_title, "topic": s.topic,
                 "mode": s.mode, "difficulty": s.difficulty, "language": s.language, "status": s.status,
                 "hotseat": s.hotseat,
                 "started_at": _iso(s.started_at), "user_turns": s.user_turns,
                 "overall": s.overall_score} for s in rows]

    # ------------------------------------------------------------ a turn

    @staticmethod
    def _chat_messages(turns: list[SimTurn], new_user_text: str, hotseat: bool = False,
                       participant: str | None = None) -> list[dict]:
        """History as model messages. In two-lawyer mode each lawyer's line starts with [Lawyer A] or [Lawyer B]."""
        def said(text: str, who: str | None) -> str:
            """Prefixes `text` with "[Lawyer A]"/"[Lawyer B]" in hotseat mode; unchanged otherwise."""
            return f"[Lawyer {who.upper()}] {text}" if hotseat and who else text
        msgs = [{"role": "user" if t.speaker == "user" else "assistant",
                 "content": said(t.text, t.participant) if t.speaker == "user" else t.text}
                for t in turns if t.speaker in ("user", "ai")]
        msgs.append({"role": "user", "content": said(new_user_text, participant)})
        return msgs

    @staticmethod
    def _marked(messages: list[dict]) -> list[dict]:
        """The user's lines inside delimiters, for the model only (prompt-injection defence)."""
        return [{**m, "content": prompt_guard.user_text(m["content"])} if m["role"] == "user" else m
                for m in messages]

    @staticmethod
    def _older_ai_statements(messages: list[dict], window: int) -> list[str]:
        older = [m["content"] for m in messages[:-window] if m["role"] == "assistant"]
        return [s[:prompts.OLDER_STATEMENT_CHARS] for s in older[-prompts.OLDER_STATEMENTS_MAX:]]

    def send_turn(self, session_id: str, text: str, participant: str | None = None) -> dict[str, Any]:
        """Sends the user's answer, gets and saves the AI's reply (or replies), and returns the new turns.
        Raises SessionEnded, TimeLimitReached or ValidationFailed if the turn cannot be accepted."""
        sess = self._owned_session(session_id)
        if sess.status != "active":
            raise SessionEnded()
        if sess.hotseat:
            if participant not in ("a", "b"):
                raise ValidationFailed(message="Say which lawyer is speaking.",
                                       hint="Use Lawyer A's or Lawyer B's button.")
        else:
            participant = None
        if self._seconds_left(sess) == 0:
            raise TimeLimitReached()
        if sess.user_turns >= settings.SIMULATOR_MAX_USER_TURNS:
            raise SessionEnded(message="This session reached its turn limit.",
                               hint="End the session to get your feedback.")
        answer = self._clean_input(text)
        if sess.format == "hearing":
            return self._hearing_turn(sess, answer)

        scenario = catalogue.get(sess.scenario_id)
        turns = self._turns(sess.id)
        messages = self._chat_messages(turns, answer, sess.hotseat, participant)
        window = settings.SIMULATOR_HISTORY_MESSAGES
        roles = {p["id"]: p["role"] for p in self._participants(scenario)} if sess.hotseat else None
        system = prompts.build_system(
            scenario, sess.flavour, sess.language, sess.user_turns + 1, answer,
            self._older_ai_statements(messages, window),
            grounding.authorities_for(scenario, answer),          # the knowledge-base hook: empty today
            hotseat=roles,
            glossary=self._glossary(sess.language, answer),
        )
        raw = self._ask_with_retry(self._marked(messages[-window:]), system,
                                   settings.SIMULATOR_TURN_MAX_TOKENS, TURN_TEMPERATURE)
        speakers = (split_turns(raw, scenario["ai_speaker"])
                    if scenario["mode"] == "oral_argument" and not sess.hotseat
                    else [(scenario["ai_speaker"], raw)])         # two-lawyer mode: the AI is the judge only
        replies = self._build_replies(sess.language, speakers)
        if not replies:
            raise SimulatorBusy(message="The reply came back empty.", hint="Send your answer again.")

        next_idx = (turns[-1].idx + 1) if turns else 0
        user_turn = self._add_turn(sess, next_idx, "user", answer, participant=participant)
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

    # ------------------------------------------------------------ courtroom hearings

    def list_cases(self) -> dict[str, Any]:
        """The "My cases" list. MOCK data today: see case_sources.py for what will replace it."""
        from app.simulator import case_sources
        return case_sources.list_cases(self.flavour)

    # ------------------------------------------------------------ a real case's hearing brief

    def _require_lawyer(self) -> None:
        if self.user.role != UserRole.LAWYER:
            raise NotAuthorized("Practising a real case is for the case's assigned lawyer.",
                                hint="Students can use the ready-made scenarios.")

    def _brief_view(self, c: case_brief.CaseInput, row: SimCaseBrief, cached: bool) -> dict[str, Any]:
        return {
            "case_id": row.case_id, "hearing_id": case_brief.hearing_id(row.case_id), "my_side": row.my_side,
            "notes": row.notes, "brief": row.brief, "cached": cached, "created_at": _iso(row.created_at),
            "documents_used": row.case_info.get("documents_used", []),
            "missing_documents": case_brief.missing_documents(c.case_type, c.documents),
            "case_type": c.case_type, "disclaimer": case_brief.DISCLAIMER,
        }

    def build_case_brief(self, c: case_brief.CaseInput, my_side: str, notes: str = "",
                         refresh: bool = False) -> dict[str, Any]:
        """The hearing brief of a real case: from the cache when nothing changed, else ONE model call.
        The caller has already checked that the user is the case's assigned lawyer."""
        self._require_lawyer()
        if not case_brief.is_family(c.case_type):
            raise ValidationFailed(message="The simulator practises family cases only.",
                                   hint="Divorce, maintenance, custody and inheritance cases can be practised.")
        my_side = case_brief.check_side(my_side)
        notes = re.sub(r"[ \t]+", " ", notes or "").strip()[:case_brief.MAX_NOTES_CHARS]
        passages = case_brief.retrieve_laws(c.case_type, c, notes)
        digest = case_brief.inputs_hash(c, my_side, notes, passages)
        row = self.db.get(SimCaseBrief, c.case_id)
        if row is not None and not refresh and row.inputs_hash == digest and row.lawyer_id == str(self.user.id):
            return self._brief_view(c, row, cached=True)

        prompt, used = case_brief.build_prompt(c, my_side, notes, passages)
        ai = get_ai_client()
        if not getattr(ai, "enabled", True):
            raise SimulatorBusy(message="The AI service is not set up.",
                                hint="Add GROQ_API_KEY to backend/.env and restart the backend.")
        try:
            raw = ai.complete_json(prompt, case_brief.BRIEF_SYSTEM, max_tokens=case_brief.BRIEF_MAX_TOKENS,
                                   temperature=0.2, reasoning_effort="low")
        except RateLimitedError as e:
            raise SimulatorBusy() from e
        except AIServiceUnavailable as e:
            logger.warning(f"Case brief call failed: {e.message} ({e.hint})")
            raise SimulatorBusy() from e
        brief = case_brief.normalise(raw, passages)        # raises BriefInvalid: nothing is cached
        info = {"case_id": c.case_id, "title": c.title, "case_type": c.case_type, "case_number": c.case_number,
                "court": c.court, "petitioner": c.petitioner, "respondent": c.respondent, "documents_used": used}
        if row is None:
            row = SimCaseBrief(case_id=c.case_id)
            self.db.add(row)
        row.lawyer_id, row.my_side, row.notes, row.inputs_hash = str(self.user.id), my_side, notes, digest
        row.case_info, row.brief, row.created_at = info, brief, utcnow()
        self.db.commit()
        hearing.register(case_brief.to_hearing(info, brief, my_side))
        return self._brief_view(c, row, cached=False)

    def get_case_brief(self, c: case_brief.CaseInput) -> dict[str, Any]:
        """The cached brief for this case. Raises NotFound if no brief has been built for this lawyer."""
        self._require_lawyer()
        row = self.db.get(SimCaseBrief, c.case_id)
        if row is None or row.lawyer_id != str(self.user.id):
            raise NotFound("This case has no hearing brief yet.", hint="Press 'Build the brief'.")
        return self._brief_view(c, row, cached=True)

    def start_case_hearing(self, c: case_brief.CaseInput, stage: str = "called", witness_id: str | None = None,
                           strictness: str | None = None, language: str = "en") -> dict[str, Any]:
        """Start the courtroom from the case's brief; the user acts for the side chosen in the brief."""
        self._require_lawyer()
        row = self.db.get(SimCaseBrief, c.case_id)
        if row is None or row.lawyer_id != str(self.user.id):
            raise NotFound("This case has no hearing brief yet.", hint="Build the brief first.")
        h = self._load_case_hearing(c.case_id)
        return self._open_hearing(h, case_brief.side_letter(row.my_side), stage, witness_id, strictness, language)

    def _script(self, sess: SimSession, lines: list[dict[str, str]], next_idx: int) -> list[SimTurn]:
        """Save scripted lines (the reader, the opposing counsel's opening, the judge's calls): no model call."""
        out = []
        for n, ln in enumerate(lines):
            out.append(self._add_turn(sess, next_idx + n, "ai", ln["text"], ln["persona"], character=ln.get("witness_id")))
        return out

    def start_hearing(self, hearing_id: str, side: str, stage: str = "called", witness_id: str | None = None,
                      strictness: str | None = None, language: str = "en") -> dict[str, Any]:
        """Starts a courtroom session for a ready-made catalogue hearing. Raises NotFound for a
        real-case hearing id (those start only through the case-brief endpoint)."""
        if case_brief.is_case_hearing(hearing_id):
            # A real case's hearing starts only through POST /simulator/case-briefs/{id}/start, which
            # checks that the user is the case's assigned lawyer.
            raise NotFound("Hearing not found.", hint="Pick a case from My cases.")
        return self._open_hearing(hearing.get(hearing_id), side, stage, witness_id, strictness, language)

    def _open_hearing(self, h: dict[str, Any], side: str, stage: str = "called", witness_id: str | None = None,
                      strictness: str | None = None, language: str = "en") -> dict[str, Any]:
        language = self._check_language(language)
        if side not in hearing.SIDES:
            raise ValidationFailed(message="Pick a side: a or b.", hint="Choose whom you act for.")
        if stage not in hearing.START_STAGES:
            raise ValidationFailed(message="The hearing cannot start at that stage.",
                                   hint="Start at the beginning, at witnesses, or at final arguments.")
        if strictness is not None and strictness not in hearing.STRICTNESS:
            raise ValidationFailed(message="Strictness must be gentle, standard or strict.", hint="Choose the judge's style.")
        if stage == "witnesses":
            witness_id = witness_id or (h["witnesses"][0]["id"] if h["witnesses"] else hearing.PARTY_WITNESS)
            hearing.witness_of(h, side, witness_id)
        else:
            witness_id = None
        if stage == "called":
            stage = "my_response"                       # the opening is scripted: the user answers next
            lines = hearing.opening_script(h, side, language)
        elif stage == "my_response":
            lines = hearing.opening_script(h, side, language)
        elif stage == "witnesses":
            lines = hearing.witness_script(h, side, witness_id, language, with_case_call=True)
        else:
            lines = hearing.final_script(h, side, language, with_case_call=True)
        sess = SimSession(
            id=str(uuid.uuid4()), user_id=str(self.user.id), user_role=self.user.role.value, flavour=self.flavour,
            language=language, hotseat=False, scenario_id=h["id"], scenario_title=h["title"], topic=h["topic"],
            mode="hearing", difficulty=h["difficulty"], format="hearing", side=side, stage=stage, witness_id=witness_id,
            strictness=strictness or ("strict" if self.flavour == "lawyer" else "gentle"),
            time_limit_seconds=h["time_limit_minutes"] * 60 if self.flavour == "lawyer" else None,
        )
        self.db.add(sess)
        self.db.flush()
        self._script(sess, lines, 0)
        self.db.commit()
        return self._session_view(sess, self._turns(sess.id))

    def _hearing_turn(self, sess: SimSession, answer: str) -> dict[str, Any]:
        h = hearing.get(sess.scenario_id)
        if sess.stage == "order":
            raise SessionEnded(message="The judge has announced the order.", hint="End the session to get your feedback.")
        turns = self._turns(sess.id)
        window = settings.SIMULATOR_HISTORY_MESSAGES
        language = sess.language
        if sess.stage == "witnesses":
            wid = sess.witness_id
            wscen, wflavour = hearing.witness_scenario(h, sess.side, wid)
            mine = [t for t in turns if t.character == wid and t.speaker in ("user", "ai")]
            messages = self._chat_messages(mine, answer)
            n_user = 1 + sum(1 for t in mine if t.speaker == "user")
            system = prompts.build_system(wscen, wflavour, language, n_user, answer,
                                          self._older_ai_statements(messages, window), None)
            raw = self._ask_with_retry(self._marked(messages[-window:]), system,
                                       settings.SIMULATOR_TURN_MAX_TOKENS, TURN_TEMPERATURE)
            replies = self._build_replies(language, [("witness", raw)])
            character = wid
        else:
            rest = [t for t in turns if t.character is None]           # the witnesses' own exchanges are kept apart
            messages = self._chat_messages(rest, answer)
            system = hearing.build_judge_system(
                h, sess.side, sess.stage, sess.strictness or "standard", language, sess.user_turns + 1, answer,
                self._older_ai_statements(messages, window), turns, grounding.authorities_for(self._scenario(sess), answer),
                glossary=self._glossary(language, answer))
            raw = self._ask_with_retry(self._marked(messages[-window:]), system,
                                       settings.SIMULATOR_TURN_MAX_TOKENS, TURN_TEMPERATURE)
            replies = self._build_replies(language, split_turns(raw, "judge"))
            character = None
        if not replies:
            raise SimulatorBusy(message="The reply came back empty.", hint="Send your answer again.")
        next_idx = (turns[-1].idx + 1) if turns else 0
        user_turn = self._add_turn(sess, next_idx, "user", answer, character=character)
        ai_turns = [self._add_turn(sess, next_idx + 1 + n, "ai", body, who, character=character)
                    for n, (who, body) in enumerate(replies)]
        sess.user_turns += 1
        self.db.commit()
        return {
            "user_turn": self._turn_view(user_turn, sess),
            "ai_turn": self._turn_view(ai_turns[0], sess),
            "ai_turns": [self._turn_view(t, sess) for t in ai_turns],
            "user_turns": sess.user_turns,
            "seconds_remaining": self._seconds_left(sess),
        }

    def advance_stage(self, session_id: str, stage: str, witness_id: str | None = None) -> dict[str, Any]:
        """Move the hearing on: to a witness, to final arguments, or to the judge's order. Forward only
        (a different witness may follow another). The order is the one stage that calls the model."""
        sess = self._owned_session(session_id)
        if sess.format != "hearing":
            raise ValidationFailed(message="This session has no stages.", hint="Stages belong to courtroom hearings.")
        if sess.status != "active":
            raise SessionEnded()
        if self._seconds_left(sess) == 0:
            raise TimeLimitReached()
        h = hearing.get(sess.scenario_id)
        order = hearing.STAGES
        if stage not in ("witnesses", "final_arguments", "order"):
            raise ValidationFailed(message="The hearing can move to witnesses, final arguments or the order.",
                                   hint="Use the stage buttons.")
        if sess.stage == "order":
            raise SessionEnded(message="The judge has already announced the order.", hint="End the session for feedback.")
        same_witness = stage == "witnesses" and sess.stage == "witnesses" and witness_id == sess.witness_id
        if order.index(stage) < order.index(sess.stage) or same_witness:
            raise ValidationFailed(message="The hearing has already passed that stage.",
                                   hint="Use the next stage, or pick a different witness.")
        turns = self._turns(sess.id)
        next_idx = (turns[-1].idx + 1) if turns else 0
        if stage == "witnesses":
            hearing.witness_of(h, sess.side, witness_id)
            self._script(sess, hearing.witness_script(h, sess.side, witness_id, sess.language, with_case_call=False), next_idx)
            sess.witness_id = witness_id
        elif stage == "final_arguments":
            self._script(sess, hearing.final_script(h, sess.side, sess.language, with_case_call=False), next_idx)
        else:
            self._announce_order(sess, h, turns, next_idx)
        sess.stage = stage
        self.db.commit()
        fresh = [t for t in self._turns(sess.id) if t.idx >= next_idx]
        return {"stage": sess.stage, "witness_id": sess.witness_id, "turns": [self._turn_view(t, sess) for t in fresh],
                "seconds_remaining": self._seconds_left(sess)}

    def _announce_order(self, sess: SimSession, h: dict[str, Any], turns: list[SimTurn], next_idx: int) -> None:
        """The judge's order: one model call from the case and what was said. Nothing is saved if it fails."""
        said = [t.text[:200] for t in turns if t.speaker == "user" and t.character is None][-4:]
        evidence = hearing.evidence_heard(h, turns)
        system = hearing.build_order_system(h, sess.side, sess.language, self._glossary(sess.language, " ".join(said)))
        if evidence:
            system += "\n\n" + evidence
        body = "Counsel's main submissions:\n" + ("\n".join(f"- {s}" for s in said) or "- (counsel made no submissions)")
        raw = self._ask([{"role": "user", "content": f"{body}\n\nAnnounce your order."}], system,
                        settings.SIMULATOR_TURN_MAX_TOKENS, TURN_TEMPERATURE)
        judge_parts = [body for who, body in split_turns(raw, "judge") if who == "judge"]   # the order is the judge's alone
        order = cap_reply(" ".join(judge_parts), sess.language, "judge", max_sentences=3, max_words=80)
        if not order:
            raise SimulatorBusy(message="The order came back empty.", hint="Press the button again.")
        self._script(sess, [hearing.order_announcement(sess.language), {"persona": "judge", "text": order}], next_idx)

    # ------------------------------------------------------------ coach hint

    def hint(self, session_id: str) -> dict[str, Any]:
        """Gets and saves one coach hint for a student session. Raises NotAuthorized in lawyer or
        hotseat mode, SessionEnded if inactive, and ValidationFailed once the hint limit is reached."""
        sess = self._owned_session(session_id)
        if sess.hotseat:
            raise NotAuthorized("There is no coach in two-lawyer mode.",
                                hint="Two real people take turns; the judge is the only AI.")
        if sess.flavour != "student":
            raise NotAuthorized("Coach hints are only in student mode.",
                                hint="Lawyer mode is the realistic version, without hints.")
        if sess.status != "active":
            raise SessionEnded()
        if sess.hints_used >= HINT_LIMIT:
            raise ValidationFailed(message=f"You have used all {HINT_LIMIT} hints for this session.",
                                   hint="Keep going on your own, or end the session for feedback.")
        scenario = self._scenario(sess)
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
        return {"hint": self._turn_view(turn, sess), "hints_used": sess.hints_used, "hint_limit": HINT_LIMIT}

    # ------------------------------------------------------------ end + feedback

    def end_session(self, session_id: str) -> dict[str, Any]:
        """Marks an active session ended and returns its feedback report (generating it if needed)."""
        sess = self._owned_session(session_id)
        if sess.status == "active":
            sess.status = "ended"
            sess.ended_at = utcnow()
            self.db.commit()
        return self.report(session_id)

    def report(self, session_id: str) -> dict[str, Any]:
        """The stored feedback; made now (one model call, or one per lawyer in two-lawyer mode) if the
        session ended without it, for instance because the service was busy."""
        sess = self._owned_session(session_id)
        if sess.status == "active":
            raise SessionActive()
        turns = self._turns(sess.id)
        if sess.user_turns > 0:
            if sess.hotseat:
                self._generate_hotseat_feedback(sess, turns)
            elif sess.feedback is None:
                self._generate_feedback(sess, turns)
        return self._report_view(sess, turns)

    def _score(self, prompt: str, user_texts: list[str], stats: dict[str, Any]) -> dict[str, Any]:
        """One feedback call, checked by scoring.normalise. Raises SimulatorBusy or FeedbackInvalid."""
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
        return {**body, "stats": stats, "disclaimer": scoring.DISCLAIMER,
                "generated_by": "an AI language model (Groq), from a fixed rubric",
                "feedback_language": "English", "generated_at": _iso(utcnow())}

    def _duration(self, sess: SimSession) -> int:
        ended = _aware(sess.ended_at) or utcnow()
        return int((ended - _aware(sess.started_at)).total_seconds())

    def _generate_feedback(self, sess: SimSession, turns: list[SimTurn]) -> None:
        scenario = self._scenario(sess)
        transcript = [(t.speaker, t.text) for t in turns if t.speaker in ("user", "ai")]
        user_texts = [t.text for t in turns if t.speaker == "user"]
        stats = scoring.session_stats(user_texts, sess.hints_used, self._duration(sess), sess.time_limit_seconds)
        prompt = prompts.build_feedback_prompt(scenario, sess.flavour, sess.language, transcript, stats)
        report = self._score(prompt, user_texts, stats)
        sess.feedback = report
        sess.overall_score = report["overall"]
        sess.scores = {k: v["score"] for k, v in report["criteria"].items()}
        self.db.commit()

    def _generate_hotseat_feedback(self, sess: SimSession, turns: list[SimTurn]) -> None:
        """One feedback call per lawyer, each judging only that lawyer's own lines. A lawyer already
        marked is not marked again, so a retry after a busy service redoes only what is missing."""
        scenario = catalogue.get(sess.scenario_id)
        done = dict((sess.feedback or {}).get("participants", {}))
        roles = {p["id"]: p["role"] for p in self._participants(scenario)}
        for who in ("a", "b"):
            mine = [t.text for t in turns if t.speaker == "user" and t.participant == who]
            if who in done or not mine:
                continue
            transcript = [(("user" if t.participant == who else "other") if t.speaker == "user" else "ai", t.text)
                          for t in turns if t.speaker in ("user", "ai")]
            stats = scoring.session_stats(mine, 0, self._duration(sess), sess.time_limit_seconds)
            prompt = prompts.build_feedback_prompt(scenario, sess.flavour, sess.language, transcript, stats,
                                                   user_role=roles[who], participant=who)
            done[who] = self._score(prompt, mine, stats)
            sess.feedback = {"hotseat": True, "participants": dict(done)}      # a new dict, so the change is saved
            self.db.commit()
        if sess.feedback is None and done:
            sess.feedback = {"hotseat": True, "participants": dict(done)}
            self.db.commit()

    def _report_view(self, sess: SimSession, turns: list[SimTurn]) -> dict[str, Any]:
        view = self._session_view(sess, turns)
        scenario = self._scenario(sess)
        reports = None
        if sess.hotseat:
            done = (sess.feedback or {}).get("participants", {})
            reports = {who: done.get(who) for who in ("a", "b")}
        has_feedback = any(reports.values()) if sess.hotseat else sess.feedback is not None
        return {
            "session": {k: view[k] for k in ("id", "status", "flavour", "language", "hotseat", "started_at",
                                              "ended_at", "user_turns", "hints_used", "time_limit_seconds", "format")},
            "scenario": view["scenario"],
            "hearing": view["hearing"],
            "participants": view["participants"],
            "expected": catalogue.reveal(scenario),      # the marker's guide, shown only after the session
            "report": None if sess.hotseat else sess.feedback,
            "reports": reports,                          # two-lawyer mode: {"a": report, "b": report}
            "note": None if has_feedback else "No answers were given, so there is nothing to score.",
            "disclaimer": scoring.DISCLAIMER,
            "transcript": [self._turn_view(t, sess) for t in turns if t.speaker != "coach"],
        }

    # ------------------------------------------------------------ progress

    def progress(self, student_id: str) -> dict[str, Any]:
        """The current user's practice-progress summary. Raises NotAuthorized if `student_id` is not their own."""
        if str(student_id) != str(self.user.id):
            raise NotAuthorized("You can only see your own progress.",
                                hint="Open your own progress page.")
        rows = self.db.scalars(
            select(SimSession).where(SimSession.user_id == str(self.user.id), SimSession.status == "ended",
                                     SimSession.user_turns > 0, SimSession.hotseat.is_(False))
            .order_by(SimSession.ended_at))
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
