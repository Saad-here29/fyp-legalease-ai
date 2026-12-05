"""Practice Simulator (FR-PS-01..04): catalogue, routes, turn flow, coach hints,
rubric scoring and progress. The language model is ALWAYS a fake here: these
tests never reach Groq or any other provider."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.client import RateLimitedError
from app.ai.prompt_guard import user_text
from app.core.exceptions import AIServiceUnavailable
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.enums import UserRole
from app.models.user import User
from app.simulator import (  # noqa: F401  (models registers the tables)
    catalogue,
    facts,
    grounding,
    models,
    prompts,
    scoring,
)
from app.simulator.db import SimBase, get_sim_db
from app.simulator.errors import FeedbackInvalid
from app.simulator.models import SimSession, utcnow
from app.simulator import service
from app.simulator.service import (
    HINT_LIMIT,
    SimulatorService,
    cap_reply,
    split_speaker,
    split_turns,
)


def hidden_texts(scenario):
    return [f["text"] for f in facts.hidden_facts(scenario)]


SCENARIO = "fam-custody-xexam"          # a cross-examination of a witness
JUDGE_SCENARIO = "fam-custody-argument"  # a judge who also speaks for the other side
INTERVIEW = "fam-khula-interview"       # a client interview
AUTHORITIES_HEADER = "AUTHORITIES (laws and judgments you may cite"


# ------------------------------------------------------------------ fakes

class FakeAI:
    """Stands in for AIClient. Records every call; replies come from a queue."""

    enabled = True

    def __init__(self):
        self.chat_calls: list[dict] = []
        self.json_calls: list[dict] = []
        self.chat_replies: list = []
        self.json_replies: list = []

    def chat(self, history, system="", *, max_tokens=0, reasoning_effort=None, temperature=0.3):
        self.chat_calls.append({"history": list(history), "system": system, "max_tokens": max_tokens,
                                "reasoning_effort": reasoning_effort})
        reply = self.chat_replies.pop(0) if self.chat_replies else f"Reply number {len(self.chat_calls)}."
        if isinstance(reply, Exception):
            raise reply
        return reply

    def complete_json(self, prompt, system, *, max_tokens, temperature=0.0, reasoning_effort="low"):
        self.json_calls.append({"prompt": prompt, "system": system, "max_tokens": max_tokens})
        reply = self.json_replies.pop(0) if self.json_replies else GOOD_FEEDBACK
        if isinstance(reply, Exception):
            raise reply
        return reply


GOOD_FEEDBACK = """{
  "scores": {
    "legal_accuracy": {"score": 6, "quote": "where were you standing", "comment": "Sound start."},
    "structure": {"score": 7, "quote": "", "comment": "One fact at a time."},
    "clarity": {"score": 8, "quote": "", "comment": "Short questions."},
    "relevance": {"score": 5, "quote": "", "comment": "Missed the loan."},
    "etiquette": {"score": 9, "quote": "", "comment": "Respectful."}
  },
  "strengths": ["Short closed questions"],
  "improvements": ["Ask about the first police statement"],
  "missed_points": ["The unpaid loan"],
  "summary": "A tidy cross-examination that missed the motive."
}"""


@pytest.fixture(autouse=True)
def fake_ai(monkeypatch):
    fake = FakeAI()
    monkeypatch.setattr("app.simulator.service.get_ai_client", lambda: fake)

    def _never(*_a, **_k):
        raise AssertionError("a test reached the real AI client")
    monkeypatch.setattr("app.ai.client.get_ai_client", _never)
    return fake


@pytest.fixture
def sim_db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SimBase.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()
    eng.dispose()


def _user(db, email, role):
    u = User(email=email, password_hash=hash_password("x"), full_name=email.split("@")[0], role=role,
             is_active=True, is_verified=True)
    db.add(u)
    db.commit()
    db.refresh(u)
    # Plain values, not the ORM object: the route closes the (shared) main-database session
    # before the model call, which would leave a held ORM object detached.
    return SimpleNamespace(id=u.id, role=u.role, token_version=u.token_version, email=u.email)


def _hdr(u):
    return {"Authorization": f"Bearer {create_access_token(u.id, u.role.value, u.token_version)}"}


@pytest.fixture
def api(client, db_session, sim_db):
    app.dependency_overrides[get_sim_db] = lambda: sim_db
    users = {
        "student": _user(db_session, "student1@gmail.com", UserRole.STUDENT),
        "student2": _user(db_session, "student2@gmail.com", UserRole.STUDENT),
        "lawyer": _user(db_session, "counsel1@gmail.com", UserRole.LAWYER),
        "client": _user(db_session, "client1@gmail.com", UserRole.CLIENT),
    }
    return client, users


def _start(client, user, scenario=SCENARIO):
    r = client.post("/api/v1/simulator/sessions", json={"scenario_id": scenario}, headers=_hdr(user))
    assert r.status_code == 201, r.text
    return r.json()


def _say(client, user, sid, text):
    return client.post(f"/api/v1/simulator/sessions/{sid}/turns", json={"text": text}, headers=_hdr(user))


# ------------------------------------------------------------------ catalogue (FR-PS-01)

NEW_4D = {"fam-khula-pretrial-argument", "fam-interim-maintenance-argument", "fam-dower-demand-interview",
          "fam-custody-return-argument", "fam-polygamy-xexam", "fam-restitution-argument", "fam-cruelty-interview",
          "fam-orphaned-grandchild-argument"}


def test_catalogue_has_twenty_family_law_scenarios_in_three_modes():
    items = catalogue.all_scenarios()
    assert len(items) == 20 and len({s["id"] for s in items}) == 20
    assert NEW_4D <= {s["id"] for s in items}                            # the eight Phase 4D scenarios
    assert set(catalogue.TOPICS) == {s["topic"] for s in items}           # every family-law topic is used
    assert {s["mode"] for s in items} == set(catalogue.MODES)
    assert not {"criminal", "commercial", "civil"} & set(catalogue.TOPICS)
    text = " ".join(s["title"] + s["summary"] for s in items).lower()
    assert "bail" not in text and "cheque" not in text and "invoice" not in text


def test_every_scenario_has_the_structure_for_a_grounded_version():
    for s in catalogue.all_scenarios():
        assert all(s[k] for k in catalogue.REQUIRED), s["id"]
        for block, keys in catalogue.NESTED.items():
            assert all(s[block][k] for k in keys), (s["id"], block)
        sheet = s["fact_sheet"]
        assert [f["id"] for f in sheet["facts"]] == list(range(1, len(sheet["facts"]) + 1))     # numbered facts
        assert any(f["visibility"] == "public" for f in sheet["facts"]) and len(hidden_texts(s)) >= 3
        assert len(sheet["does_not_know"]) >= 3
        for f in facts.hidden_facts(s):
            assert f["triggers"]["en"] and f["triggers"]["ur"], (s["id"], f["id"])
        assert s["retrieval_hints"] and s["opening_line_ur"]
        assert catalogue.public(s)["review_status"] == "mock data, to be reviewed by a lawyer"


def test_the_judge_opens_with_an_attempt_at_reconciliation_in_both_languages():
    judges = [s for s in catalogue.all_scenarios() if s["mode"] == "oral_argument"]
    assert len(judges) == 9 and all(s["ai_speaker"] == "judge" for s in judges)
    for s in judges:
        assert any(w in s["opening_line"].lower() for w in ("reconcil", "settle")), s["id"]
        assert any(w in s["opening_line_ur"] for w in ("صلح", "طے")), s["id"]


def test_public_view_never_carries_the_ai_secrets():
    for s in catalogue.all_scenarios():
        pub = catalogue.public(s)
        assert not {"ai_persona", "fact_sheet", "opposing_theory", "expected_points", "retrieval_hints"} & set(pub)
        assert set(pub["case_file"]) == set(s["user_sees"])


def test_an_interview_shows_only_the_intake_note_not_the_papers():
    s = catalogue.get(INTERVIEW)
    assert list(catalogue.public(s)["case_file"]) == ["facts"] and s["case_file"]["documents"]


def test_catalogue_filters():
    assert {s["topic"] for s in catalogue.search(topic="maintenance")} == {"maintenance"}
    assert {s["mode"] for s in catalogue.search(mode="oral_argument")} == {"oral_argument"}
    assert {s["difficulty"] for s in catalogue.search(difficulty="hard")} == {"hard"}
    assert [s["id"] for s in catalogue.search(q="paternal aunt")] == [SCENARIO]
    assert catalogue.search(q="no such thing xyz") == []


def test_unknown_scenario_is_404(api):
    client, u = api
    r = client.post("/api/v1/simulator/sessions", json={"scenario_id": "nope"}, headers=_hdr(u["student"]))
    assert r.status_code == 404


def test_system_prompts_stay_small_enough_for_the_groq_minute():
    """A turn's prompt must stay near 500 tokens. This only guards against bloat, in words."""
    for s in catalogue.all_scenarios():
        every_trigger = " ".join(w for f in facts.hidden_facts(s) for w in f["triggers"]["en"])
        system = prompts.build_system(s, "lawyer", "en", 1, every_trigger, [])      # worst case: 2 hidden facts shown
        assert len(system.split()) < 560, (s["id"], len(system.split()))


# ------------------------------------------------------------------ access

def test_simulator_needs_a_login_and_refuses_clients(api):
    client, u = api
    assert client.get("/api/v1/simulator/scenarios").status_code == 401
    r = client.get("/api/v1/simulator/scenarios", headers=_hdr(u["client"]))
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_authorized"


def test_scenario_route_hides_secrets_and_filters(api):
    client, u = api
    r = client.get("/api/v1/simulator/scenarios", headers=_hdr(u["student"]))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == len(catalogue.all_scenarios()) and body["flavour"] == "student"
    raw = r.text
    for s in catalogue.all_scenarios():
        for secret in (hidden_texts(s) + s["opposing_theory"]["argument_points"]
                       + s["expected_points"]["questions_to_ask"]):
            assert secret not in raw
    r = client.get("/api/v1/simulator/scenarios?topic=talaq&difficulty=medium", headers=_hdr(u["lawyer"]))
    assert [s["id"] for s in r.json()["items"]] == ["fam-talaq-interview"]


# ------------------------------------------------------------------ sessions

def test_start_session_student_and_lawyer_modes(api):
    client, u = api
    s = _start(client, u["student"])
    assert s["flavour"] == "student" and s["time_limit_seconds"] is None and s["hint_limit"] == HINT_LIMIT
    assert [t["speaker"] for t in s["turns"]] == ["ai"]
    assert s["turns"][0]["text"] == catalogue.get(SCENARIO)["opening_line"] and s["language"] == "en"
    assert s["turns"][0]["persona"] == "witness"
    l = _start(client, u["lawyer"])                                  # noqa: E741
    assert l["flavour"] == "lawyer" and l["time_limit_seconds"] == 8 * 60
    assert l["hint_limit"] == 0 and 0 < l["seconds_remaining"] <= 8 * 60


def test_session_belongs_to_its_owner(api):
    client, u = api
    sid = _start(client, u["student"])["id"]
    assert client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student"])).status_code == 200
    assert client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student2"])).status_code == 404
    assert _say(client, u["student2"], sid, "hello there").status_code == 404


# ------------------------------------------------------------------ a turn (FR-PS-02)

def test_turn_saves_both_sides_and_calls_the_model_once(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    fake_ai.chat_replies = ["Witness: *nods* I was at the gate, sir. It was late. I saw him clearly. Truly."]
    r = _say(client, u["student"], sid, "  Where   were you standing?  ")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user_turn"]["text"] == "Where were you standing?"
    assert body["ai_turn"]["text"] == "I was at the gate, sir. It was late. I saw him clearly."   # label, action, 4th sentence cut
    assert body["user_turns"] == 1
    assert len(fake_ai.chat_calls) == 1
    call = fake_ai.chat_calls[0]
    # The user's line reaches the model inside delimiters (prompt-injection defence).
    assert call["history"][-1] == {"role": "user", "content": user_text("Where were you standing?")}
    assert call["reasoning_effort"] == "low" and call["max_tokens"] <= 600
    assert "Shaheen Bibi" in call["system"] and "FACTS IN FRONT OF YOU" in call["system"]
    assert "I don't remember" in call["system"] and body["ai_turn"]["persona"] == "witness"
    again = client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student"])).json()
    assert [t["speaker"] for t in again["turns"]] == ["ai", "user", "ai"]


def test_twelve_turns_stay_coherent_and_short(api, fake_ai):
    """The window stays small, yet the AI is reminded of what it said before."""
    client, u = api
    sid = _start(client, u["student"])["id"]
    for i in range(1, 13):
        fake_ai.chat_replies = [f"Statement {i} about the night."]
        assert _say(client, u["student"], sid, f"Question number {i} please").status_code == 200
    assert len(fake_ai.chat_calls) == 12
    assert all(len(c["history"]) <= 8 for c in fake_ai.chat_calls)           # short history
    assert all(c["history"][-1]["role"] == "user" for c in fake_ai.chat_calls)
    last = fake_ai.chat_calls[-1]
    assert "WHAT YOU SAID EARLIER" in last["system"] and "Statement 1 about the night." in last["system"]
    assert "Statement 11 about the night." not in last["system"]             # still inside the window, not repeated
    assert "WHAT YOU SAID EARLIER" not in fake_ai.chat_calls[0]["system"]
    full = client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student"])).json()
    assert full["user_turns"] == 12 and len(full["turns"]) == 25              # opening line + 12 pairs


def test_busy_model_saves_nothing_and_says_try_again(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    for err in (RateLimitedError("429", 5), AIServiceUnavailable(message="x", hint="Groq: RateLimitError")):
        fake_ai.chat_replies = [err]
        r = _say(client, u["student"], sid, "Do you recall the time?")
        assert r.status_code == 503
        assert r.json()["error"]["code"] == "simulator_busy" and "again" in r.json()["error"]["hint"].lower()
    full = client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student"])).json()
    assert full["user_turns"] == 0 and len(full["turns"]) == 1               # nothing was saved: no duplicates on retry
    assert _say(client, u["student"], sid, "Do you recall the time?").status_code == 200


def test_empty_and_overlong_answers_are_refused_without_a_model_call(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    assert _say(client, u["student"], sid, "   ").status_code == 422
    assert _say(client, u["student"], sid, "word " * 400).status_code == 422
    assert fake_ai.chat_calls == []


def test_an_empty_model_reply_is_a_busy_error_not_a_blank_turn(api, fake_ai):
    """A blank reply is retried once (larger token cap) before giving up."""
    client, u = api
    sid = _start(client, u["student"])["id"]
    fake_ai.chat_replies = ["   ", "   "]
    r = _say(client, u["student"], sid, "Tell me about the torch.")
    assert r.status_code == 503
    assert len(fake_ai.chat_calls) == 2
    assert fake_ai.chat_calls[1]["max_tokens"] == fake_ai.chat_calls[0]["max_tokens"] * 2


def test_a_reply_cut_short_by_the_token_limit_is_retried_with_a_bigger_cap(api, fake_ai):
    """A reply with no terminal punctuation at all (the token cap cut it off mid-sentence) is
    retried once with a larger cap, rather than shown or dropped as-is."""
    client, u = api
    sid = _start(client, u["student"])["id"]
    fake_ai.chat_replies = ["I was at the gate and then I saw", "I was at the gate and then I saw him"]
    r = _say(client, u["student"], sid, "Where were you standing?")
    assert r.status_code == 200, r.text
    assert len(fake_ai.chat_calls) == 2
    assert fake_ai.chat_calls[1]["max_tokens"] == fake_ai.chat_calls[0]["max_tokens"] * 2
    assert r.json()["ai_turn"]["text"]  # the turn is never blank


def test_a_speaker_cut_short_even_after_retry_gets_a_fallback_line_not_silence():
    """_build_replies is where a speaker whose chunk was non-empty before cap_reply but empty
    after it (cut short even past the retry in _ask_with_retry) gets a short in-character
    fallback line instead of silently vanishing from the turn."""
    replies = SimulatorService._build_replies("en", [("judge", "Continue, counsel."), ("counsel", "*trails off*")])
    assert [who for who, _ in replies] == ["judge", "counsel"]
    assert replies[1][1] == service.FALLBACK_LINE[("en", "counsel")]
    # A speaker the model never tagged at all is still just absent, not a fallback line.
    assert SimulatorService._build_replies("en", [("judge", "Continue, counsel.")]) == [("judge", "Continue, counsel.")]


def test_a_429_from_groq_tells_the_user_to_wait_not_silence(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    fake_ai.chat_replies = [RateLimitedError("429", 17)]
    r = _say(client, u["student"], sid, "Do you recall the time?")
    assert r.status_code == 503
    assert "rate-limited" in r.json()["error"]["message"].lower()
    assert "17 seconds" in r.json()["error"]["hint"]
    # A Groq 429 inside chat() arrives as AIServiceUnavailable with a "rate limited" hint (client.py).
    fake_ai.chat_replies = [AIServiceUnavailable(message="x", hint="Groq: rate limited (retry after 9s).")]
    r = _say(client, u["student"], sid, "Do you recall the time?")
    assert r.status_code == 503 and "rate-limited" in r.json()["error"]["message"].lower()
    assert len(fake_ai.chat_calls) == 2                       # no silent retry loop on a 429


def test_judge_addressing_opposing_counsel_gives_counsel_the_next_turn(api, fake_ai):
    """When the judge's own line in a hearing addresses opposing counsel directly, the next system
    prompt must make the model answer as counsel, not stay silent on that side."""
    client, u = api
    s = _start_hearing(client, u["student"])
    sid = s["id"]
    fake_ai.chat_replies = ["JUDGE: Opposing counsel, how do you respond to this claim?"]
    r = _say(client, u["student"], sid, "My client never received notice.")
    assert r.status_code == 200, r.text
    fake_ai.chat_replies = ["OPPOSING COUNSEL: Your Honour, my client disputes that account entirely."]
    r2 = _say(client, u["student"], sid, "Please answer the court.")
    assert r2.status_code == 200, r2.text
    last_system = fake_ai.chat_calls[-1]["system"]
    assert "must start with opposing counsel" in last_system.lower()
    assert r2.json()["ai_turn"]["persona"] == "counsel"


def test_long_hearing_keeps_the_prompt_bounded(api, fake_ai):
    """Many turns into a hearing, the live history window and the 'what was said before' aid both
    stay capped, so the prompt does not grow without bound."""
    client, u = api
    s = _start_hearing(client, u["student"])
    sid = s["id"]
    for i in range(1, 16):
        fake_ai.chat_replies = [f"JUDGE: Noted, point {i}."]
        assert _say(client, u["student"], sid, f"Submission number {i}.").status_code == 200
    assert len(fake_ai.chat_calls) == 15
    assert all(len(c["history"]) <= 8 for c in fake_ai.chat_calls)
    last_system = fake_ai.chat_calls[-1]["system"]
    assert len(last_system) < 20_000


def test_lawyer_time_limit_ends_turns(api, sim_db):
    client, u = api
    sid = _start(client, u["lawyer"])["id"]
    sess = sim_db.get(SimSession, sid)
    sess.started_at = utcnow() - timedelta(minutes=9)
    sim_db.commit()
    r = _say(client, u["lawyer"], sid, "One more question")
    assert r.status_code == 409 and r.json()["error"]["code"] == "time_limit_reached"
    assert client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(u["lawyer"])).status_code == 200  # still ends


def test_hostile_and_patient_modes_differ_and_judge_interrupts_long_answers(api, fake_ai):
    client, u = api
    s_id = _start(client, u["student"])["id"]
    l_id = _start(client, u["lawyer"])["id"]
    _say(client, u["student"], s_id, "Where were you standing?")
    _say(client, u["lawyer"], l_id, "Where were you standing?")
    student_sys, lawyer_sys = fake_ai.chat_calls[0]["system"], fake_ai.chat_calls[1]["system"]
    assert "cooperative" in student_sys and "hostile" in lawyer_sys

    long_text = "my submission is that " + "the petitioner is innocent " * 12
    for who in ("student", "lawyer"):
        sid = _start(client, u[who], JUDGE_SCENARIO)["id"]
        _say(client, u[who], sid, long_text)
    student_judge, lawyer_judge = fake_ai.chat_calls[-2]["system"], fake_ai.chat_calls[-1]["system"]
    assert prompts.INTERRUPT_LINE in lawyer_judge and prompts.INTERRUPT_LINE not in student_judge
    sid = _start(client, u["lawyer"], JUDGE_SCENARIO)["id"]
    _say(client, u["lawyer"], sid, "The grounds are delay and ill health.")
    assert prompts.INTERRUPT_LINE not in fake_ai.chat_calls[-1]["system"]   # a short answer is not interrupted


# ------------------------------------------------------------------ coach hint

def test_coach_hint_for_students_only_with_a_limit(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    for n in range(1, HINT_LIMIT + 1):
        fake_ai.chat_replies = [f"Try asking about the light, hint {n}."]
        r = client.post(f"/api/v1/simulator/sessions/{sid}/hint", headers=_hdr(u["student"]))
        assert r.status_code == 200 and r.json()["hints_used"] == n
    r = client.post(f"/api/v1/simulator/sessions/{sid}/hint", headers=_hdr(u["student"]))
    assert r.status_code == 422 and "hints" in r.json()["error"]["message"]
    full = client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student"])).json()
    assert [t["speaker"] for t in full["turns"]].count("coach") == HINT_LIMIT
    # Hints never reach the witness: the next turn's history has user and AI lines only.
    fake_ai.chat_calls.clear()
    _say(client, u["student"], sid, "Where were you standing?")
    assert all("hint" not in m["content"] for m in fake_ai.chat_calls[0]["history"])
    lawyer_sid = _start(client, u["lawyer"])["id"]
    r = client.post(f"/api/v1/simulator/sessions/{lawyer_sid}/hint", headers=_hdr(u["lawyer"]))
    assert r.status_code == 403


# ------------------------------------------------------------------ feedback (FR-PS-03)

def test_end_session_makes_one_feedback_call_and_stores_the_report(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    _say(client, u["student"], sid, "Where were you standing when you saw him?")
    _say(client, u["student"], sid, "Was the torch working that night?")
    r = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(u["student"]))
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert len(fake_ai.json_calls) == 1
    assert set(rep["criteria"]) == set(scoring.CRITERIA)
    assert rep["overall"] == 69.0                  # 0.30*6 + 0.20*7 + 0.20*8 + 0.15*5 + 0.15*9 = 6.9 -> 69.0
    assert rep["band"] == "Good"
    assert rep["criteria"]["legal_accuracy"]["quote"] == "where were you standing"
    assert rep["criteria"]["legal_accuracy"]["quote_verified"] is True
    assert rep["improvements"] and rep["missed_points"] and rep["stats"]["user_turns"] == 2
    exp = r.json()["expected"]["expected_points"]                     # the marker's guide appears only now
    assert exp["issues_to_raise"] and exp["laws_to_cite"]
    assert "AI" in r.json()["disclaimer"] and "learning aid" in r.json()["disclaimer"]
    prompt = fake_ai.json_calls[0]["prompt"]
    assert "Where were you standing" in prompt and "Secret facts" in prompt and "Expected issues" in prompt
    assert "Session language: English" in prompt
    assert [t["speaker"] for t in r.json()["transcript"]] == ["ai", "user", "ai", "user", "ai"]
    # Stored: reading the report again makes no second model call.
    again = client.get(f"/api/v1/simulator/sessions/{sid}/report", headers=_hdr(u["student"]))
    assert again.json()["report"]["overall"] == 69.0 and len(fake_ai.json_calls) == 1
    # An ended session takes no more turns.
    assert _say(client, u["student"], sid, "One more").status_code == 409


def test_a_quote_the_user_never_said_is_not_shown(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    _say(client, u["student"], sid, "Where were you standing when you saw him?")
    fake_ai.json_replies = [GOOD_FEEDBACK.replace("where were you standing", "I put it to you that you lied")]
    rep = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(u["student"])).json()["report"]
    c = rep["criteria"]["legal_accuracy"]
    assert c["quote"] is None and c["quote_verified"] is False and c["score"] == 6


def test_end_without_answers_has_no_feedback_and_no_model_call(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    r = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(u["student"]))
    assert r.status_code == 200 and r.json()["report"] is None and "nothing to score" in r.json()["note"]
    assert fake_ai.json_calls == []


def test_report_of_a_running_session_is_refused(api):
    client, u = api
    sid = _start(client, u["student"])["id"]
    r = client.get(f"/api/v1/simulator/sessions/{sid}/report", headers=_hdr(u["student"]))
    assert r.status_code == 409 and r.json()["error"]["code"] == "session_active"


def test_busy_or_unreadable_feedback_can_be_retried_without_losing_the_session(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    _say(client, u["student"], sid, "Where were you standing when you saw him?")
    fake_ai.json_replies = [RateLimitedError("429", 4), "this is not json", GOOD_FEEDBACK]
    h = _hdr(u["student"])
    r = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=h)
    assert r.status_code == 503 and r.json()["error"]["code"] == "simulator_busy"
    r = client.get(f"/api/v1/simulator/sessions/{sid}/report", headers=h)           # session already ended
    assert r.status_code == 502 and r.json()["error"]["code"] == "feedback_invalid"
    r = client.get(f"/api/v1/simulator/sessions/{sid}/report", headers=h)
    assert r.status_code == 200 and r.json()["report"]["overall"] == 69.0
    assert len(fake_ai.json_calls) == 3


# ------------------------------------------------------------------ progress (FR-PS-04)

def _finish(client, user, scenario, fake_ai, scores):
    sid = _start(client, user, scenario)["id"]
    _say(client, user, sid, "Where were you standing when you saw him?")
    body = {"scores": {k: {"score": v, "quote": "", "comment": "ok"} for k, v in zip(scoring.CRITERIA, scores, strict=False)},
            "strengths": ["a"], "improvements": ["b"], "missed_points": [], "summary": "s"}
    import json
    fake_ai.json_replies = [json.dumps(body)]
    assert client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(user)).status_code == 200
    return sid


def test_progress_per_student_and_the_fr_ps_04_url(api, fake_ai):
    client, u = api
    me = u["student"]
    empty = client.get("/api/v1/simulator/progress", headers=_hdr(me)).json()
    assert empty["sessions_completed"] == 0 and empty["average_overall"] is None and empty["trend"] == []
    _finish(client, me, SCENARIO, fake_ai, (4, 4, 4, 4, 4))
    _finish(client, me, INTERVIEW, fake_ai, (8, 8, 8, 8, 8))
    _start(client, me)                                                # a session left running does not count
    prog = client.get(f"/api/v1/students/{me.id}/progress", headers=_hdr(me))
    assert prog.status_code == 200
    p = prog.json()
    assert p["sessions_completed"] == 2 and p["average_overall"] == 60.0 and p["best_overall"] == 80.0
    assert [t["overall"] for t in p["trend"]] == [40.0, 80.0]
    assert p["by_topic"] == {"custody_guardianship": 40.0, "khula_dissolution": 80.0}
    assert p["scenarios_tried"] == 2 and p["scenarios_total"] == len(catalogue.all_scenarios())
    same = client.get(f"/api/v1/simulator/students/{me.id}/progress", headers=_hdr(me)).json()
    assert same["average_overall"] == 60.0
    other = client.get(f"/api/v1/students/{me.id}/progress", headers=_hdr(u["student2"]))
    assert other.status_code == 403                                   # nobody else reads it
    assert client.get("/api/v1/simulator/progress", headers=_hdr(u["student2"])).json()["sessions_completed"] == 0


# ------------------------------------------------------------------ scoring logic (no HTTP)

def _raw(**scores):
    return {"scores": {k: {"score": v, "quote": "", "comment": "c"} for k, v in scores.items()}}


def test_overall_is_the_weighted_mean_and_ignores_the_models_own_total():
    raw = _raw(legal_accuracy=10, structure=10, clarity=10, relevance=10, etiquette=10)
    raw["overall"] = 12
    assert scoring.normalise(raw, [])["overall"] == 100.0
    raw = _raw(legal_accuracy=0, structure=10, clarity=10, relevance=10, etiquette=10)
    assert scoring.normalise(raw, [])["overall"] == 70.0                    # legal accuracy carries 30%


def test_scores_are_clamped_rounded_and_missing_ones_reweighted():
    n = scoring.normalise(_raw(legal_accuracy=14, structure=-3, clarity="7.6", relevance=None), [])
    assert n["criteria"]["legal_accuracy"]["score"] == 10 and n["criteria"]["structure"]["score"] == 0
    assert n["criteria"]["clarity"]["score"] == 8
    assert n["criteria"]["relevance"]["score"] is None and n["criteria"]["etiquette"]["score"] is None
    assert n["criteria"]["etiquette"]["comment"] == "Not scored."          # no comment was given for it
    # weights 0.30, 0.20, 0.20 re-spread: (0.3*10 + 0.2*0 + 0.2*8) / 0.7
    assert n["overall"] == pytest.approx(100 * (3.0 + 0 + 1.6) / 10 / 0.7, abs=0.1)


def test_no_scores_at_all_is_an_error():
    with pytest.raises(FeedbackInvalid):
        scoring.normalise({"scores": {}}, [])
    with pytest.raises(FeedbackInvalid):
        scoring.normalise({"summary": "x"}, [])


def test_quote_check_ignores_case_and_punctuation_and_short_quotes():
    said = ["Was the torch working, that night?"]
    assert scoring.quote_in("was the torch working that night", said)
    assert not scoring.quote_in("torch", said)                      # under three words never counts
    assert not scoring.quote_in("did you sleep at your post", said)
    assert not scoring.quote_in("", said)


def test_parse_json_accepts_fences_and_surrounding_text_but_not_garbage():
    assert scoring.parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert scoring.parse_json('Here you go: {"a": 1} Thanks.') == {"a": 1}
    for bad in ("", "no json here", "[1, 2]", "{broken"):
        with pytest.raises(FeedbackInvalid):
            scoring.parse_json(bad)


@pytest.mark.parametrize("score,label", [(100, "Strong"), (80, "Strong"), (79.9, "Good"), (60, "Good"),
                                         (59, "Developing"), (40, "Developing"), (39, "Needs work"), (None, "Not scored")])
def test_bands(score, label):
    assert scoring.band(score) == label


def test_progress_aggregation_trend_weakest_and_change():
    def s(i, overall, **scores):
        base = dict.fromkeys(scoring.CRITERIA, 5)
        base.update(scores)
        return {"id": str(i), "scenario_id": f"sc{i % 3}", "title": f"T{i}", "topic": "talaq" if i % 2 else "maintenance",
                "mode": "oral_argument", "difficulty": "easy", "ended_at": f"2026-11-0{i}T10:00:00+00:00",
                "overall": overall, "scores": base, "user_turns": 5, "hints_used": 1, "seconds": 600}
    rows = [s(1, 40, clarity=2), s(2, 50, clarity=3), s(3, 60), s(4, 70), s(5, 80), s(6, None)]
    rows[5]["scores"] = None
    p = scoring.progress(rows, 12)
    assert p["sessions_completed"] == 6 and p["sessions_scored"] == 5
    assert p["average_overall"] == 60.0 and p["best_overall"] == 80
    assert p["change_first3_to_last3"] == 20.0                      # mean(60,70,80) - mean(40,50,60)
    assert p["weakest_criterion"] == "clarity" and p["minutes_practised"] == 60.0 and p["hints_used"] == 6
    assert [t["overall"] for t in p["trend"]] == [40, 50, 60, 70, 80]
    assert p["recent"][0]["id"] == "6"                              # newest first
    assert scoring.progress([], 12)["average_overall"] is None


# ------------------------------------------------------------------ prompts and reply clean-up

def test_cap_reply_keeps_three_short_sentences_without_labels_or_actions():
    assert cap_reply("One. Two. Three. Four. Five.") == "One. Two. Three."
    assert cap_reply("**Witness:** *shifts* I was asleep, sir.") == "I was asleep, sir."
    assert cap_reply('"I saw him."') == "I saw him."
    long = " ".join(f"word{i}" for i in range(200)) + "."
    assert cap_reply(long) == long and "..." not in cap_reply(long)        # never cut in the middle of a sentence
    assert cap_reply("") == "" and cap_reply("  *sighs*  ") == ""


def test_older_statements_are_only_what_fell_out_of_the_window():
    msgs = [{"role": "assistant" if i % 2 == 0 else "user", "content": f"m{i}"} for i in range(20)]
    older = __import__("app.simulator.service", fromlist=["SimulatorService"]).SimulatorService._older_ai_statements(msgs, 8)
    assert older == ["m0", "m2", "m4", "m6", "m8", "m10"]           # the assistant lines in msgs[:12]
    assert all(len(s) <= prompts.OLDER_STATEMENT_CHARS for s in older)


def test_system_prompt_carries_the_scenario_but_not_the_users_words():
    s = catalogue.get(SCENARIO)
    system = prompts.build_system(s, "student", "en", 1, "SECRET-USER-PHRASE", [])
    assert s["ai_role"] in system and all(f["text"] in system for f in s["fact_sheet"]["facts"]
                                          if f["visibility"] == "public")
    assert not any(h in system for h in hidden_texts(s))               # nothing hidden without a trigger
    assert "SECRET-USER-PHRASE" not in system
    assert "invent nothing" in system and "at most 60 words" in system


# ------------------------------------------------------------------ the family-court judge

def test_the_judge_tries_reconciliation_on_the_first_exchange_only(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"], JUDGE_SCENARIO)["id"]
    _say(client, u["student"], sid, "My client has tried; the husband refused to talk.")
    _say(client, u["student"], sid, "Then I ask the court to hear the welfare argument.")
    first, second = fake_ai.chat_calls[0]["system"], fake_ai.chat_calls[1]["system"]
    assert prompts.RECONCILE_LINE in first and prompts.RECONCILE_LINE not in second


def test_in_oral_argument_the_judge_also_speaks_for_the_other_side(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"], JUDGE_SCENARIO)["id"]
    fake_ai.chat_replies = ["OPPOSING COUNSEL: My Lady, the mother has remarried. That changes the home.",
                            "JUDGE: Counsel, what is the evidence for that?", "Please continue."]
    personas = []
    for text in ("The child is settled.", "He is doing well at school.", "I ask for custody."):
        r = _say(client, u["student"], sid, text)
        personas.append((r.json()["ai_turn"]["persona"], r.json()["ai_turn"]["text"]))
    assert personas[0] == ("counsel", "My Lady, the mother has remarried. That changes the home.")
    assert personas[1] == ("judge", "Counsel, what is the evidence for that?")
    assert personas[2][0] == "judge"                                     # no tag: the judge
    system = fake_ai.chat_calls[0]["system"]
    assert "OPPOSING COUNSEL" in system and "THE OTHER SIDE'S CASE" in system and "CASE FILE" in system
    # A witness or a client never gets the other side's case or a speaker tag.
    wid = _start(client, u["student"], SCENARIO)["id"]
    _say(client, u["student"], wid, "Where were you standing?")
    assert "THE OTHER SIDE'S CASE" not in fake_ai.chat_calls[-1]["system"]


def test_split_speaker_tags():
    assert split_speaker("JUDGE: Go on.", "judge") == ("judge", "Go on.")
    assert split_speaker("**Opposing Counsel:** No, my lady.", "judge") == ("counsel", "No, my lady.")
    assert split_speaker("[JUDGE]: Proceed.", "judge") == ("judge", "Proceed.")
    assert split_speaker("Just text.", "judge") == ("judge", "Just text.")


def test_the_fact_sheet_rule_names_what_to_say_when_it_does_not_cover_a_question():
    w = prompts.build_system(catalogue.get(SCENARIO), "student", "en", 2, "q", [])
    j = prompts.build_system(catalogue.get(JUDGE_SCENARIO), "student", "en", 2, "q", [])
    c = prompts.build_system(catalogue.get(INTERVIEW), "student", "ur", 2, "q", [])
    assert "I don't remember." in w and "the only facts you have" in w and "YOU DO NOT KNOW" in w
    assert "That is not in the file before me." in j
    assert "مجھے یاد نہیں۔" in c                                          # the same rule, in Urdu


# ------------------------------------------------------------------ grounding hook (not connected)

def test_the_knowledge_base_hook_returns_nothing_today_and_adds_no_authorities_block(api, fake_ai):
    assert grounding.authorities_for(catalogue.get(JUDGE_SCENARIO), "anything") == []
    client, u = api
    sid = _start(client, u["student"], JUDGE_SCENARIO)["id"]
    _say(client, u["student"], sid, "The welfare of the child comes first.")
    assert AUTHORITIES_HEADER not in fake_ai.chat_calls[0]["system"]


def test_authorities_from_the_hook_reach_the_judge_but_never_a_witness(api, fake_ai, monkeypatch):
    auth = grounding.Authority("statute", "Guardians and Wards Act, 1890, s.17", "welfare of the minor")
    monkeypatch.setattr("app.simulator.service.grounding.authorities_for", lambda *_a, **_k: [auth])
    client, u = api
    jid = _start(client, u["student"], JUDGE_SCENARIO)["id"]
    _say(client, u["student"], jid, "The welfare of the child comes first.")
    assert AUTHORITIES_HEADER in fake_ai.chat_calls[-1]["system"] and "s.17" in fake_ai.chat_calls[-1]["system"]
    wid = _start(client, u["student"], SCENARIO)["id"]
    _say(client, u["student"], wid, "Where were you standing?")
    assert AUTHORITIES_HEADER not in fake_ai.chat_calls[-1]["system"]


# ------------------------------------------------------------------ Urdu mode

URDU_REPLY = "جی، میں بچے سے دو بار ملی ہوں۔ آخری بار آٹھ ماہ پہلے۔ باقی مجھے یاد نہیں۔"


def test_an_urdu_session_opens_in_urdu_and_the_model_is_told_to_reply_in_urdu(api, fake_ai):
    client, u = api
    r = client.post("/api/v1/simulator/sessions", json={"scenario_id": SCENARIO, "language": "ur"},
                    headers=_hdr(u["student"]))
    assert r.status_code == 201 and r.json()["language"] == "ur"
    assert r.json()["turns"][0]["text"] == catalogue.get(SCENARIO)["opening_line_ur"]
    sid = r.json()["id"]
    fake_ai.chat_replies = [URDU_REPLY]
    out = _say(client, u["student"], sid, "آپ نے بچے کو کتنی بار دیکھا؟")
    assert out.status_code == 200
    system = fake_ai.chat_calls[0]["system"]
    assert "Urdu script" in system and "never Roman Urdu" in system and "FIR, affidavit" in system
    assert "reply in English" not in system
    assert out.json()["ai_turn"]["text"] == "جی، میں بچے سے دو بار ملی ہوں۔ آخری بار آٹھ ماہ پہلے۔"   # 2 sentences at most
    assert out.json()["user_turn"]["text"] == "آپ نے بچے کو کتنی بار دیکھا؟"


def test_the_language_can_be_switched_mid_session_and_is_checked(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"])["id"]
    h = _hdr(u["student"])
    r = client.patch(f"/api/v1/simulator/sessions/{sid}/language", json={"language": "ur"}, headers=h)
    assert r.status_code == 200 and r.json()["language"] == "ur"
    _say(client, u["student"], sid, "کیا آپ وہاں تھیں؟")
    assert "Urdu script" in fake_ai.chat_calls[0]["system"]
    assert client.patch(f"/api/v1/simulator/sessions/{sid}/language", json={"language": "fr"}, headers=h).status_code == 422
    bad = client.post("/api/v1/simulator/sessions", json={"scenario_id": SCENARIO, "language": "fr"}, headers=h)
    assert bad.status_code == 422


def test_urdu_feedback_is_asked_in_english_and_the_users_urdu_quote_is_verified(api, fake_ai):
    client, u = api
    sid = client.post("/api/v1/simulator/sessions", json={"scenario_id": SCENARIO, "language": "ur"},
                      headers=_hdr(u["student"])).json()["id"]
    _say(client, u["student"], sid, "آپ نے بچے کو آخری بار کب دیکھا تھا؟")
    fake_ai.json_replies = [GOOD_FEEDBACK.replace("where were you standing", "آخری بار کب دیکھا")]
    rep = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(u["student"])).json()["report"]
    prompt = fake_ai.json_calls[0]["prompt"]
    assert "Session language: Urdu" in prompt and "comment in English" in fake_ai.json_calls[0]["system"]
    assert rep["criteria"]["legal_accuracy"]["quote_verified"] is True
    assert rep["feedback_language"] == "English"


def test_urdu_replies_are_capped_at_two_sentences_with_the_urdu_full_stop():
    assert cap_reply("پہلا جملہ۔ دوسرا جملہ۔ تیسرا جملہ۔", "ur") == "پہلا جملہ۔ دوسرا جملہ۔"
    assert cap_reply("کیا آپ وہاں تھیں؟ جی ہاں۔ پھر کیا ہوا؟", "ur") == "کیا آپ وہاں تھیں؟ جی ہاں۔"
    assert cap_reply("One. Two. Three. Four.", "en") == "One. Two. Three."
    assert "FIR" in cap_reply("میں نے FIR درج کرائی۔", "ur")                # English terms stay as they are
    long = " ".join(["لفظ"] * 100) + "۔"
    assert cap_reply(long, "ur") == long                                     # one long sentence is kept whole


def test_older_statements_helper_is_a_static_method():
    msgs = [{"role": "assistant" if i % 2 == 0 else "user", "content": f"m{i}"} for i in range(20)]
    assert SimulatorService._older_ai_statements(msgs, 8) == ["m0", "m2", "m4", "m6", "m8", "m10"]


# ------------------------------------------------------------------ one speaker per bubble

TAGGED_REPLIES = [
    "Noted. Please produce the reports.Opposing Counsel: The father says a boy needs him. Please explain.",
    "Noted. Please produce the reports. Opposing Counsel: The father says a boy needs him.",
    "Noted.\nOPPOSING COUNSEL: The father says a boy needs him.",
    "JUDGE: Go on. **Opposing Counsel:** The father disagrees. JUDGE: Answer that.",
    "Opposing counsel: My Lady, the mother remarried. Judge: Counsel, your response?",
]


@pytest.mark.parametrize("raw", TAGGED_REPLIES)
def test_an_inner_speaker_tag_splits_the_reply_and_no_piece_holds_two_speakers(raw):
    pieces = split_turns(raw, "judge")
    assert len(pieces) >= 2
    for who, text in pieces:
        assert who in ("judge", "counsel") and text
        assert split_turns(text, who) == [(who, text)]                     # no tag is left inside a piece
        assert "counsel:" not in text.lower() and "judge:" not in text.lower() and "**" not in text
    assert [w for w, _ in pieces] == [w for n, (w, _) in enumerate(pieces) if n == 0 or w != pieces[n - 1][0]]


def test_split_turns_details():
    assert split_turns("Noted. Please produce the reports.Opposing Counsel: The father says a boy needs him.", "judge") == [
        ("judge", "Noted. Please produce the reports."), ("counsel", "The father says a boy needs him.")]
    assert split_turns("JUDGE: One. JUDGE: Two.", "judge") == [("judge", "One. Two.")]        # same speaker: joined
    assert split_turns("Opposing counsel: Hello.", "judge") == [("counsel", "Hello.")]       # a leading tag sets the speaker
    assert split_turns("", "judge") == [] and split_turns("JUDGE:", "judge") == []
    assert split_turns("The judge: said so earlier.", "witness") == [("witness", "The judge: said so earlier.")]


def test_a_reply_with_two_speakers_becomes_two_bubbles_in_the_session(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"], JUDGE_SCENARIO)["id"]
    fake_ai.chat_replies = ["Noted. Please produce the school reports.Opposing Counsel: The father says a boy "
                            "needs his father. How does the remarriage not affect Hamza?"]
    r = _say(client, u["student"], sid, "The child is doing well at school.").json()
    assert [(t["persona"], t["text"]) for t in r["ai_turns"]] == [
        ("judge", "Noted. Please produce the school reports."),
        ("counsel", "The father says a boy needs his father. How does the remarriage not affect Hamza?")]
    assert r["ai_turn"] == r["ai_turns"][0] and r["user_turns"] == 1
    full = client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student"])).json()
    assert [t["speaker"] for t in full["turns"]] == ["ai", "user", "ai", "ai"]
    assert [t["idx"] for t in full["turns"]] == [0, 1, 2, 3]
    assert all("Counsel:" not in t["text"] and "Judge:" not in t["text"] for t in full["turns"])


def test_a_witness_reply_is_never_split(api, fake_ai):
    client, u = api
    sid = _start(client, u["student"], SCENARIO)["id"]
    fake_ai.chat_replies = ["I saw him twice. Judge: that is what I said."]
    r = _say(client, u["student"], sid, "How often did you visit?").json()
    assert len(r["ai_turns"]) == 1 and r["ai_turns"][0]["persona"] == "witness"


# ------------------------------------------------------------------ the model only sees allowed facts

def test_a_hidden_fact_is_not_in_the_prompt_until_its_trigger_appears(api, fake_ai):
    client, u = api
    s = catalogue.get(SCENARIO)
    plot = next(f for f in facts.hidden_facts(s) if "plot" in f["text"])
    sid = _start(client, u["student"], SCENARIO)["id"]
    _say(client, u["student"], sid, "Please tell me what you know about the child.")
    assert plot["text"] not in fake_ai.chat_calls[0]["system"]
    assert not any(h in fake_ai.chat_calls[0]["system"] for h in hidden_texts(s))
    _say(client, u["student"], sid, "Is there a dispute between you and the mother's family over a plot?")
    assert plot["text"] in fake_ai.chat_calls[1]["system"]
    _say(client, u["student"], sid, "Thank you, madam.")                     # and it is gone again
    assert plot["text"] not in fake_ai.chat_calls[2]["system"]


def test_at_most_two_hidden_facts_are_shown_the_strongest_first():
    s = catalogue.get(SCENARIO)
    everything = "visit last time how often told you brother heard school attendance plot dispute land"
    sel = facts.select(s, everything)
    assert len(sel.hidden) == facts.MAX_HIDDEN_PER_TURN == 2
    scores = [sum(facts.trigger_matches(tr, facts.normalise(everything))
                  for tr in f["triggers"]["en"] + f["triggers"]["ur"]) for f in facts.hidden_facts(s)]
    best = sorted(scores, reverse=True)[:2]
    shown = [scores[[h["id"] for h in facts.hidden_facts(s)].index(f["id"])] for f in sel.hidden]
    assert shown == best
    system = prompts.build_system(s, "student", "en", 1, everything, [])
    assert sum(h in system for h in hidden_texts(s)) == 2


def test_triggers_work_in_english_prefix_form_and_in_urdu():
    s = catalogue.get(SCENARIO)
    ids = lambda text: [f["id"] for f in facts.select(s, text).hidden]          # noqa: E731
    assert ids("Have you visited him?") == ids("how many visits") == [3]          # "visit" matches visited and visits
    assert ids("آپ نے بچے کو آخری بار کب دیکھا") == [3]                           # Urdu trigger
    assert ids("پلاٹ کا جھگڑا") == [6]
    assert ids("Hello") == [] and ids("") == [] and ids("Tell me about yourself") == []
    assert facts.normalise("ميرا بھائي") == facts.normalise("میرا بھائی")          # Arabic letter variants are one letter


def test_a_neutral_opening_question_reveals_no_hidden_fact_in_any_scenario():
    """General check on every scenario: nothing hidden is shown to a question with no trigger in it."""
    for s in catalogue.all_scenarios():
        for neutral in ("Please tell me what happened.", "Hello, please begin.", "Go on.", "Good morning."):
            system = prompts.build_system(s, "student", "en", 2, neutral, [])
            assert not any(h in system for h in hidden_texts(s)), (s["id"], neutral)


def test_the_prompt_lists_only_shown_facts_and_what_the_character_does_not_know():
    s = catalogue.get(SCENARIO)
    system = prompts.build_system(s, "student", "en", 2, "who told you?", [])
    for f in s["fact_sheet"]["facts"]:
        assert (f"[{f['id']}] {f['text']}" in system) == (f["visibility"] == "public" or f["id"] == 4)
    assert "YOU DO NOT KNOW: " + "; ".join(s["fact_sheet"]["does_not_know"]) in system
    assert "the child's school report" in system and 'say "I don\'t remember."' in system


def test_selection_does_not_depend_on_the_session_language_or_the_role():
    s = catalogue.get(INTERVIEW)
    en = prompts.build_system(s, "student", "en", 2, "What does the nikahnama say?", [])
    ur = prompts.build_system(s, "lawyer", "ur", 2, "What does the nikahnama say?", [])
    hidden_in = lambda system: [h for h in hidden_texts(s) if h in system]       # noqa: E731
    assert hidden_in(en) == hidden_in(ur) and len(hidden_in(en)) == 1


# ------------------------------------------------------------------ the judge is short

def test_the_judge_and_opposing_counsel_are_told_and_held_to_two_short_sentences(api, fake_ai):
    assert "at most 2 short sentences" in prompts.build_system(catalogue.get(JUDGE_SCENARIO), "student", "en", 2, "x", [])
    assert "at most 2 short sentences" in prompts.build_system(catalogue.get(JUDGE_SCENARIO), "student", "ur", 2, "x", [])
    assert "at most 2 short sentences" not in prompts.build_system(catalogue.get(SCENARIO), "student", "en", 2, "x", [])
    client, u = api
    sid = _start(client, u["student"], JUDGE_SCENARIO)["id"]
    fake_ai.chat_replies = ["One. Two. Three. Four.", "JUDGE: Please explain. OPPOSING COUNSEL: First. Second. Third."]
    assert _say(client, u["student"], sid, "My submission.").json()["ai_turn"]["text"] == "One. Two."
    r = _say(client, u["student"], sid, "Another.").json()
    assert [t["text"] for t in r["ai_turns"]] == ["Please explain.", "First. Second."]


@pytest.mark.parametrize("raw,expected", [
    ("Please produce the reports. Tell me about the school and the", "Please produce the reports."),
    ("One. Two. Three and the rest was cut o", "One. Two."),
    ("A single sentence that was cut off in the mid", "A single sentence that was cut off in the mid"),   # nothing else to keep
    ("Short. " + "word " * 60 + "and more.", "Short."),                       # the second sentence would pass the word limit
])
def test_a_reply_is_only_cut_at_a_sentence_end(raw, expected):
    out = cap_reply(raw, "en", "judge")
    assert out == expected and "..." not in out and "\u2026" not in out


# ------------------------------------------------------------------ rubric anchors

def test_every_criterion_has_anchors_for_a_3_a_6_and_a_9():
    assert len(prompts.RUBRIC) == 5
    for key, _label, _desc, anchors in prompts.RUBRIC:
        assert set(anchors) == {3, 6, 9} and all(anchors.values()), key
        assert f"3 = {anchors[3]}" in prompts.FEEDBACK_SYSTEM and f"6 = {anchors[6]}" in prompts.FEEDBACK_SYSTEM
        assert f"9 = {anchors[9]}" in prompts.FEEDBACK_SYSTEM
    assert "4 or less" in prompts.FEEDBACK_SYSTEM and "relevance cannot be above 4" in prompts.FEEDBACK_SYSTEM


# ------------------------------------------------------------------ two lawyers at one laptop (hot-seat)

def _start_hot(client, user, scenario=JUDGE_SCENARIO, language="en"):
    r = client.post("/api/v1/simulator/sessions", json={"scenario_id": scenario, "language": language, "hotseat": True},
                    headers=_hdr(user))
    assert r.status_code == 201, r.text
    return r.json()


def _say_as(client, user, sid, text, who):
    return client.post(f"/api/v1/simulator/sessions/{sid}/turns", json={"text": text, "participant": who},
                       headers=_hdr(user))


def test_the_catalogue_offers_two_lawyer_mode_only_for_hearings():
    for s in catalogue.all_scenarios():
        pub = catalogue.public(s)
        assert pub["hotseat_available"] == (s["mode"] == "oral_argument")
        assert ("opposing_role" in pub) == pub["hotseat_available"]
        if s["mode"] == "oral_argument":
            assert s["opposing_role"] and s["opposing_role"] != s["user_role"]


def test_two_lawyer_mode_needs_a_hearing_and_opens_to_both_counsel(api):
    client, u = api
    r = client.post("/api/v1/simulator/sessions", json={"scenario_id": SCENARIO, "hotseat": True}, headers=_hdr(u["student"]))
    assert r.status_code == 422 and "hearing" in r.json()["error"]["message"]
    s = _start_hot(client, u["student"])
    assert s["hotseat"] is True
    assert [(p["id"], p["label"]) for p in s["participants"]] == [("a", "Lawyer A"), ("b", "Lawyer B")]
    assert s["participants"][1]["role"] == catalogue.get(JUDGE_SCENARIO)["opposing_role"]
    assert s["turns"][0]["text"].startswith(prompts.HOTSEAT_OPENING["en"])
    assert catalogue.get(JUDGE_SCENARIO)["opening_line"] in s["turns"][0]["text"]
    ur = _start_hot(client, u["student"], language="ur")
    assert ur["turns"][0]["text"].startswith(prompts.HOTSEAT_OPENING["ur"])
    single = _start(client, u["student"], JUDGE_SCENARIO)
    assert single["hotseat"] is False and single["participants"] is None


def test_a_two_lawyer_turn_must_say_who_is_speaking_and_one_judge_answers_both(api, fake_ai):
    client, u = api
    sid = _start_hot(client, u["student"])["id"]
    assert _say(client, u["student"], sid, "No side given.").status_code == 422
    assert client.post(f"/api/v1/simulator/sessions/{sid}/turns", json={"text": "x", "participant": "c"},
                       headers=_hdr(u["student"])).status_code == 422
    assert fake_ai.chat_calls == []
    fake_ai.chat_replies = ["Counsel for the mother, what is the evidence?", "Counsel for the father, your reply?"]
    a = _say_as(client, u["student"], sid, "The child is settled with his mother.", "a").json()
    b = _say_as(client, u["student"], sid, "The father can give him more time.", "b").json()
    assert a["user_turn"]["participant"] == "a" and b["user_turn"]["participant"] == "b"
    assert [t["persona"] for t in a["ai_turns"] + b["ai_turns"]] == ["judge", "judge"]       # one AI, always the judge
    second = fake_ai.chat_calls[1]["history"]
    assert second[-1] == {"role": "user", "content": user_text("[Lawyer B] The father can give him more time.")}
    assert {"role": "user", "content": user_text("[Lawyer A] The child is settled with his mother.")} in second
    full = client.get(f"/api/v1/simulator/sessions/{sid}", headers=_hdr(u["student"])).json()
    assert [t["participant"] for t in full["turns"] if t["speaker"] == "user"] == ["a", "b"] and full["user_turns"] == 2


def test_the_two_lawyer_prompt_is_judge_only_and_has_no_other_side_script(api, fake_ai):
    client, u = api
    s = catalogue.get(JUDGE_SCENARIO)
    system = prompts.build_system(s, "student", "en", 1, "x", [], hotseat={"a": s["user_role"], "b": s["opposing_role"]})
    assert f"LAWYER A is {s['user_role']}" in system and f"LAWYER B is {s['opposing_role']}" in system
    assert "judge ONLY" in system and "[Lawyer A] or [Lawyer B]" in system
    assert "THE OTHER SIDE'S CASE" not in system and "OPPOSING COUNSEL:" not in system     # the lawyers argue it themselves
    assert not any(h in system for h in hidden_texts(s))
    assert "Objection" in prompts.MODE_RULES["oral_argument"]                              # judges rule on objections
    sid = _start_hot(client, u["student"])["id"]
    for n, who in enumerate("abab"):
        _say_as(client, u["student"], sid, f"Submission number {n}.", who)
    sys_prompts = [c["system"] for c in fake_ai.chat_calls]
    assert [prompts.RECONCILE_LINE in p for p in sys_prompts] == [True, True, False, False]   # both lawyers get the first exchange


def test_a_tag_from_the_model_never_makes_a_second_speaker_in_two_lawyer_mode(api, fake_ai):
    client, u = api
    sid = _start_hot(client, u["student"])["id"]
    fake_ai.chat_replies = ["OPPOSING COUNSEL: My Lady, I object. Please explain."]
    r = _say_as(client, u["student"], sid, "My submission.", "a").json()
    assert len(r["ai_turns"]) == 1 and r["ai_turns"][0]["persona"] == "judge"
    assert not r["ai_turns"][0]["text"].upper().startswith("OPPOSING COUNSEL")


def test_there_is_no_coach_in_two_lawyer_mode(api):
    client, u = api
    sid = _start_hot(client, u["student"])["id"]
    assert client.post(f"/api/v1/simulator/sessions/{sid}/hint", headers=_hdr(u["student"])).status_code == 403


def _hot_session_with_turns(client, u, fake_ai):
    sid = _start_hot(client, u["student"])["id"]
    _say_as(client, u["student"], sid, "The welfare of the child is paramount here.", "a")
    _say_as(client, u["student"], sid, "The mother has remarried and that changes the home.", "b")
    _say_as(client, u["student"], sid, "He is doing well at school with her.", "a")
    return sid


def test_feedback_and_scores_are_kept_per_participant(api, fake_ai):
    client, u = api
    sid = _hot_session_with_turns(client, u, fake_ai)
    quote = "welfare of the child"
    fake_ai.json_replies = [GOOD_FEEDBACK.replace("where were you standing", quote),
                            GOOD_FEEDBACK.replace("where were you standing", quote)
                            .replace('"score": 9', '"score": 4')]
    r = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(u["student"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(fake_ai.json_calls) == 2 and body["report"] is None and body["session"]["hotseat"] is True
    a, b = body["reports"]["a"], body["reports"]["b"]
    assert a["stats"]["user_turns"] == 2 and b["stats"]["user_turns"] == 1                     # each lawyer's own turns
    assert a["overall"] != b["overall"]                                                        # scored separately
    # Lawyer A really said the quote; Lawyer B did not, so B's copy of it is dropped.
    assert a["criteria"]["legal_accuracy"]["quote_verified"] is True
    assert b["criteria"]["legal_accuracy"]["quote_verified"] is False
    first, second = fake_ai.json_calls[0]["prompt"], fake_ai.json_calls[1]["prompt"]
    assert "USER: The welfare of the child is paramount here." in first
    assert "OTHER LAWYER: The mother has remarried" in first and "JUDGE:" in first
    assert "USER: The mother has remarried" in second and "OTHER LAWYER: The welfare of the child" in second
    s = catalogue.get(JUDGE_SCENARIO)
    assert s["opposing_theory"]["argument_points"][0] in second                                # B is marked against its own side
    assert s["expected_points"]["issues_to_raise"][0] in first and s["expected_points"]["issues_to_raise"][0] not in second
    assert f"The user played: {s['opposing_role']}" in second


def test_two_lawyer_feedback_resumes_without_repeating_a_finished_lawyer(api, fake_ai):
    client, u = api
    sid = _hot_session_with_turns(client, u, fake_ai)
    fake_ai.json_replies = [GOOD_FEEDBACK, RateLimitedError("429", 4), GOOD_FEEDBACK]
    h = _hdr(u["student"])
    r = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=h)
    assert r.status_code == 503 and len(fake_ai.json_calls) == 2
    r = client.get(f"/api/v1/simulator/sessions/{sid}/report", headers=h)
    assert r.status_code == 200 and len(fake_ai.json_calls) == 3                               # only Lawyer B was marked again
    assert r.json()["reports"]["a"] and r.json()["reports"]["b"]
    again = client.get(f"/api/v1/simulator/sessions/{sid}/report", headers=h)
    assert len(fake_ai.json_calls) == 3 and again.json()["reports"]["b"]["overall"] == r.json()["reports"]["b"]["overall"]


def test_a_lawyer_who_never_spoke_is_not_marked_and_hot_seat_stays_out_of_progress(api, fake_ai):
    client, u = api
    sid = _start_hot(client, u["student"])["id"]
    _say_as(client, u["student"], sid, "The welfare of the child is paramount here.", "a")
    body = client.post(f"/api/v1/simulator/sessions/{sid}/end", headers=_hdr(u["student"])).json()
    assert len(fake_ai.json_calls) == 1 and body["reports"]["a"] and body["reports"]["b"] is None and body["note"] is None
    prog = client.get("/api/v1/simulator/progress", headers=_hdr(u["student"])).json()
    assert prog["sessions_completed"] == 0                       # two people share one account: not added to its progress


def test_an_existing_database_gets_the_new_columns_without_losing_rows(monkeypatch, tmp_path):
    from sqlalchemy import text

    from app.simulator import db as simdb
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE sim_sessions (id VARCHAR(36) PRIMARY KEY, user_id VARCHAR(36) NOT NULL)"))
        c.execute(text("CREATE TABLE sim_turns (id INTEGER PRIMARY KEY, session_id VARCHAR(36), speaker VARCHAR(10))"))
        c.execute(text("INSERT INTO sim_sessions VALUES ('s1', 'u1')"))
    monkeypatch.setattr(simdb, "engine", eng)
    simdb._add_missing_columns()
    with eng.begin() as c:
        cols = {r[1] for r in c.execute(text("PRAGMA table_info(sim_sessions)"))}
        assert {"hotseat", "language"} <= cols and "topic" not in cols       # a required column with no default is left alone
        assert "participant" in {r[1] for r in c.execute(text("PRAGMA table_info(sim_turns)"))}
        assert c.execute(text("SELECT id, hotseat FROM sim_sessions")).fetchall() == [("s1", 0)]
    simdb._add_missing_columns()                                  # running it again changes nothing
    eng.dispose()


# ------------------------------------------------------------------ Urdu speaker labels (found in the live run)

LIVE_URDU_LABELLED = ("جج: برائے مہربانی اس بات کا دستاویزی ثبوت پیش کریں کہ حمزہ کی موجودہ گھر میں رہائش "
                      "اس کی فلاح و بہبود کے لیے کیسے بہتر ہے۔")


def test_a_short_urdu_label_at_the_start_of_a_reply_is_removed():
    out = cap_reply(LIVE_URDU_LABELLED, "ur", "judge")
    assert out.startswith("برائے مہربانی") and "جج:" not in out and out.endswith("ہے۔")
    assert cap_reply("وکیل مخالف: جناب عالی، ماں نے دوسری شادی کر لی ہے۔", "ur", "counsel") == "جناب عالی، ماں نے دوسری شادی کر لی ہے۔"
    assert cap_reply("Judge: Please proceed.", "en", "judge") == "Please proceed."          # the English rule is unchanged


def test_a_colon_later_in_an_urdu_sentence_or_with_too_few_words_after_it_is_kept():
    long_lead = "عدالت کو بتائیں کہ یہ بات کب ہوئی: پچھلے سال کے آخر میں۔"
    assert cap_reply(long_lead, "ur", "judge") == long_lead                  # five words before the colon: not a label
    assert cap_reply("جج: ٹھیک ہے۔", "ur", "judge") == "جج: ٹھیک ہے۔"        # nothing left to say if it were removed


def test_urdu_speaker_tags_split_a_reply_like_the_english_ones():
    raw = "جج: عدالت کو سکول کی رپورٹیں پیش کریں۔ مخالف وکیل: والد کہتے ہیں کہ بیٹے کو باپ کی ضرورت ہے۔"
    assert split_turns(raw, "judge") == [("judge", "عدالت کو سکول کی رپورٹیں پیش کریں۔"),
                                         ("counsel", "والد کہتے ہیں کہ بیٹے کو باپ کی ضرورت ہے۔")]
    assert split_turns("عدالت نوٹ کرتی ہے۔وکیل: جناب عالی، میں متفق نہیں ہوں۔", "judge")[1][0] == "counsel"
    assert split_turns("جج: جاری رکھیں۔ جسٹس: جلدی کریں۔", "judge") == [("judge", "جاری رکھیں۔ جلدی کریں۔")]


def test_an_urdu_reply_with_two_speakers_becomes_two_bubbles(api, fake_ai):
    client, u = api
    sid = client.post("/api/v1/simulator/sessions", json={"scenario_id": JUDGE_SCENARIO, "language": "ur"},
                      headers=_hdr(u["student"])).json()["id"]
    fake_ai.chat_replies = ["جج: سکول کی رپورٹیں پیش کریں۔ مخالف وکیل: والد کہتے ہیں کہ بیٹے کو باپ کی ضرورت ہے۔"]
    r = _say(client, u["student"], sid, "بچے کی بہتری ماں کے پاس ہے۔").json()
    assert [(t["persona"], t["text"]) for t in r["ai_turns"]] == [
        ("judge", "سکول کی رپورٹیں پیش کریں۔"), ("counsel", "والد کہتے ہیں کہ بیٹے کو باپ کی ضرورت ہے۔")]


# ------------------------------------------------------------------ server voices (edge-tts, mocked here)

REAL_VOICE_NAMES = {   # read from edge_tts.list_voices() of edge-tts 7.4.2 on 2026-11-30
    "en-GB-SoniaNeural", "en-GB-RyanNeural", "en-GB-LibbyNeural", "en-GB-ThomasNeural", "en-IN-NeerjaNeural",
    "en-IN-PrabhatNeural", "en-US-JennyNeural", "en-US-GuyNeural", "en-US-AriaNeural", "en-US-AndrewNeural",
    "en-US-AvaNeural", "en-US-BrianNeural", "ur-PK-UzmaNeural", "ur-PK-AsadNeural", "ur-IN-GulNeural", "ur-IN-SalmanNeural"}


@pytest.fixture
def fake_voice(monkeypatch, tmp_path):
    from app.core.config import settings
    from app.simulator import tts
    monkeypatch.setattr(settings, "SIMULATOR_TTS_CACHE_DIR", str(tmp_path / "tts"))
    calls = []

    async def fetch(text, voice):
        calls.append((text, voice))
        return b"ID3" + text.encode("utf8")[:40]
    monkeypatch.setattr(tts, "_fetch", fetch)
    return calls


def test_every_role_has_its_own_voice_in_each_language_and_gender():
    from app.simulator import tts
    for lang in tts.LANGUAGES:
        for gender in tts.GENDERS:
            voices = [tts.voice_for(lang, role, gender) for role in tts.ROLES]
            assert all(v.name in REAL_VOICE_NAMES for v in voices), (lang, gender)
            assert len({(v.name, v.rate, v.pitch) for v in voices}) == len(tts.ROLES), (lang, gender)   # all six differ
            if lang == "en":
                assert len({v.name for v in voices}) == len(tts.ROLES)         # English: six different voices
    assert tts.voice_for("en", "judge", "f").name == "en-GB-SoniaNeural" and tts.voice_for("en", "judge", "m").name == "en-GB-RyanNeural"
    assert {tts.voice_for("ur", r, g).name for r in tts.ROLES for g in tts.GENDERS} <= {
        "ur-PK-UzmaNeural", "ur-PK-AsadNeural", "ur-IN-GulNeural", "ur-IN-SalmanNeural"}
    assert tts.voice_for("en", "judge", "x") == tts.voice_for("en", "judge", "m")              # unknown gender: male voice


def test_spoken_text_is_cleaned_and_limited():
    from app.simulator import tts
    assert tts.clean_text("**Judge:** *nods*  Please   proceed.") == "Judge: Please proceed."
    assert len(tts.clean_text("word " * 500)) <= tts.MAX_CHARS and tts.clean_text("  ") == ""


def test_audio_is_cached_by_text_and_voice(fake_voice):
    import asyncio

    from app.simulator import tts
    first = asyncio.run(tts.synthesize("Counsel, please proceed.", "en", "judge", "f"))
    again = asyncio.run(tts.synthesize("Counsel,   please proceed.", "en", "judge", "f"))
    other = asyncio.run(tts.synthesize("Counsel, please proceed.", "en", "judge", "m"))
    assert first[2] is False and again[2] is True and other[2] is False and again[0] == first[0]
    assert len(fake_voice) == 2                                                  # the repeat was not fetched


def test_a_dropped_request_is_retried_and_total_failure_is_reported_plainly(monkeypatch, tmp_path):
    import asyncio

    from app.core.config import settings
    from app.simulator import tts
    monkeypatch.setattr(settings, "SIMULATOR_TTS_CACHE_DIR", str(tmp_path / "tts"))
    attempts = []

    async def flaky(text, voice):
        attempts.append((voice.rate, voice.pitch))
        if len(attempts) < 3:
            raise RuntimeError("closed before audio")
        return b"ID3ok"
    monkeypatch.setattr(tts, "_fetch", flaky)
    audio, _v, _hit = asyncio.run(tts.synthesize("Please proceed.", "ur", "judge", "f"))
    assert audio == b"ID3ok" and attempts[1] == ("+0%", "+0Hz") and attempts[0] == attempts[2] != attempts[1]

    async def dead(text, voice):
        raise RuntimeError("no network")
    monkeypatch.setattr(tts, "_fetch", dead)
    with pytest.raises(tts.TTSUnavailable) as e:
        asyncio.run(tts.synthesize("Another line.", "en", "witness", "f"))
    assert "could not be reached" in e.value.message and e.value.status_code == 503


def test_tts_route(api, fake_voice):
    client, u = api
    body = {"text": "**Judge:** Please proceed.", "language": "en", "role": "judge", "gender": "f"}
    assert client.post("/api/v1/simulator/tts", json=body).status_code == 401
    assert client.post("/api/v1/simulator/tts", json=body, headers=_hdr(u["client"])).status_code == 403
    assert client.post("/api/v1/simulator/tts", json={**body, "role": "bailiff"}, headers=_hdr(u["student"])).status_code == 422
    r = client.post("/api/v1/simulator/tts", json=body, headers=_hdr(u["student"]))
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content.startswith(b"ID3")
    assert r.headers["x-tts-voice"] == "en-GB-SoniaNeural" and r.headers["x-tts-cache"] == "miss"
    assert fake_voice[0][0] == "Judge: Please proceed."                          # markdown removed before speaking
    again = client.post("/api/v1/simulator/tts", json=body, headers=_hdr(u["student"]))
    assert again.headers["x-tts-cache"] == "hit" and len(fake_voice) == 1


def test_tts_route_says_so_when_the_voice_service_is_down(api, monkeypatch, tmp_path):
    from app.core.config import settings
    from app.simulator import tts
    monkeypatch.setattr(settings, "SIMULATOR_TTS_CACHE_DIR", str(tmp_path / "tts"))

    async def dead(text, voice):
        raise RuntimeError("no network")
    monkeypatch.setattr(tts, "_fetch", dead)
    client, u = api
    r = client.post("/api/v1/simulator/tts", json={"text": "Hello there.", "language": "ur", "role": "witness", "gender": "m"},
                    headers=_hdr(u["student"]))
    assert r.status_code == 503 and r.json()["error"]["code"] == "tts_unavailable"
    assert "could not be reached" in r.json()["error"]["message"] and "browser" in r.json()["error"]["hint"]


# ------------------------------------------------------------------ courtroom hearings (full rehearsal, not an interview)

from app.simulator import case_sources, hearing  # noqa: E402

HEARING = "custody_hamza"


def _start_hearing(client, user, **kw):
    body = {"hearing_id": HEARING, "side": "a", "stage": "called", "language": "en", **kw}
    r = client.post("/api/v1/simulator/hearings/sessions", json=body, headers=_hdr(user))
    assert r.status_code == 201, r.text
    return r.json()


def _all_hidden_of_the_other_side(h, side):
    out = [f["text"] for f in h["parties"][hearing.other(side)]["facts"] if f["visibility"] == "hidden"]
    for w in h["witnesses"]:
        out += [f["text"] for f in w["facts"] if f["visibility"] == "hidden"]
    return out


def test_three_hearings_with_two_sides_each_and_a_demo_path_without_interviews():
    hs = hearing.all_hearings()
    assert len(hs) == 3 and {h["topic"] for h in hs} >= {"custody_guardianship", "khula_dissolution", "maintenance"}
    for h in hs:
        for side in hearing.SIDES:
            assert h["counsel"][side]["opening"]["en"] and h["counsel"][side]["opening"]["ur"]
            assert hearing.brief(h, side)["account"] and hearing.brief(h, side)["goals"]
        assert any(w["for"] == "a" for w in h["witnesses"]) and any(w["for"] == "b" for w in h["witnesses"])
    demo = hearing.demo_scenarios()
    assert [d["id"] for d in demo] == ["hearing-aunt", "hearing-custody", "hearing-khula"]
    assert {(d["hearing"], d["stage"]) for d in demo} == {("custody_hamza", "witnesses"), ("custody_hamza", "called"), ("khula_ayesha", "called")}
    assert all(not hearing.is_hearing(s["id"]) for s in catalogue.all_scenarios())


def test_my_cases_is_marked_mock_and_names_the_places_real_data_will_plug_in(api):
    client, u = api
    r = client.get("/api/v1/simulator/cases", headers=_hdr(u["student"]))
    assert r.status_code == 200
    body = r.json()
    assert body["mock"] is True and "MOCK" in body["notice"] and len(body["items"]) == 3
    assert [p["from"] for p in body["plugins"]] == ["Case Management", "Document Analysis", "the knowledge base"]
    assert all(p["status"] == "not connected" for p in body["plugins"])
    for c in body["items"]:
        assert c["next_hearing_days"] > 0 and len(c["parties"]) == 2 and c["case_no"] and c["witnesses"]
    assert client.get("/api/v1/simulator/cases").status_code == 401
    assert case_sources.list_cases("lawyer")["default_strictness"] == "strict"


def test_starting_a_hearing_is_scripted_with_no_model_call_and_shows_only_what_the_advocate_knows(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["student"])
    assert len(fake_ai.chat_calls) == 0 and s["format"] == "hearing" and s["hearing"]["stage"] == "my_response"
    assert [t["persona"] for t in s["turns"]] == ["reader", "judge", "counsel", "judge"]
    assert s["turns"][2]["name"] == "Mr Tahir Mahmood" and s["turns"][2]["gender"] == "m" and s["turns"][1]["gender"] == "f"
    assert s["turns"][2]["text"] == hearing.get(HEARING)["counsel"]["b"]["opening"]["en"]
    cast = s["hearing"]["cast"]
    assert cast["my_client"]["name"] == "Mehwish" and cast["opposing_party"]["name"] == "Kamran"
    assert [w["id"] for w in cast["witnesses"]] == ["aunt", "teacher", "party"]
    brief = s["hearing"]["brief"]
    assert brief["account"] and brief["documents"] and brief["goals"] and brief["their_claim"]
    blob = str(s)
    assert not any(t in blob for t in _all_hidden_of_the_other_side(hearing.get(HEARING), "a"))   # no hidden fact leaves the server


def test_acting_for_the_other_side_swaps_the_cast(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["lawyer"], side="b", language="ur")
    assert s["hearing"]["cast"]["my_client"]["name"] == "Kamran" and s["hearing"]["cast"]["opposing_counsel"]["name"] == "Ms Sana Iqbal"
    assert s["turns"][2]["text"] == hearing.get(HEARING)["counsel"]["a"]["opening"]["ur"]
    assert s["turns"][2]["persona"] == "counsel" and s["hearing"]["strictness"] == "strict"          # a lawyer: strict by default
    assert s["time_limit_seconds"] == 20 * 60


def test_starting_directly_at_a_witness_calls_the_witness_and_cross_examines_the_other_sides(api):
    client, u = api
    s = _start_hearing(client, u["student"], stage="witnesses", witness_id="aunt")
    assert [t["persona"] for t in s["turns"]] == ["reader", "judge", "witness", "judge"]
    assert s["hearing"]["stage"] == "witnesses" and s["hearing"]["witness_id"] == "aunt"
    assert "cross-examine" in s["turns"][3]["text"] and s["turns"][2]["name"] == "Shaheen Bibi" and s["turns"][2]["character"] == "aunt"
    mine = _start_hearing(client, u["student"], stage="witnesses", witness_id="teacher")
    assert "examine your witness" in mine["turns"][3]["text"]
    bad = client.post("/api/v1/simulator/hearings/sessions", json={"hearing_id": HEARING, "side": "a", "stage": "witnesses",
                                                                      "witness_id": "nobody"}, headers=_hdr(u["student"]))
    assert bad.status_code == 404
    assert client.post("/api/v1/simulator/hearings/sessions", json={"hearing_id": HEARING, "side": "c"}, headers=_hdr(u["student"])).status_code == 422
    assert client.post("/api/v1/simulator/hearings/sessions", json={"hearing_id": "zzz", "side": "a"}, headers=_hdr(u["student"])).status_code == 404


def test_the_judge_turn_has_the_cast_the_case_and_only_the_facts_the_question_touches(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["lawyer"])
    fake_ai.chat_replies.append("JUDGE: How often does the father travel? OPPOSING PARTY: About three weeks a month, My Lady.")
    r = _say(client, u["lawyer"], s["id"], "Your Honour, how many days a month is Kamran away from home on his travel?")
    assert r.status_code == 200, r.text
    system = fake_ai.chat_calls[0]["system"]
    assert "Judge Nazia Hameed" in system and "Tahir Mahmood" in system and "OPPOSING PARTY (Kamran" in system
    assert "He is Hamza's father and applies for custody." in system                            # public
    assert "travels for work about three weeks every month" in system                            # asked about: shown
    assert "school fees only twice" not in system and "plot" not in system                       # not asked about, other people's facts
    assert "impatient and strict" in system and "OPPOSING COUNSEL:" in system
    assert [(t["persona"], t["name"]) for t in r.json()["ai_turns"]] == [("judge", "Judge Nazia Hameed"), ("party", "Kamran")]
    assert "Kamran" in [t["name"] for t in r.json()["ai_turns"]]


def test_strictness_changes_the_judge_and_a_reconciliation_nudge_comes_first(api, fake_ai):
    client, u = api
    gentle = _start_hearing(client, u["student"], strictness="gentle")
    _say(client, u["student"], gentle["id"], "We would like to try to reconcile.")
    strict = _start_hearing(client, u["student"], strictness="strict")
    _say(client, u["student"], strict["id"], "We would like to try to reconcile.")
    g, st = fake_ai.chat_calls[0]["system"], fake_ai.chat_calls[1]["system"]
    assert "patient and encouraging" in g and "impatient and strict" in st
    assert prompts.RECONCILE_LINE in g and prompts.RECONCILE_LINE in st


def test_a_witness_turn_uses_that_witnesss_facts_and_only_their_own_exchange(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["student"], stage="witnesses", witness_id="aunt")
    fake_ai.chat_replies += ["I visited twice last year.", "About eight months ago."]
    r = _say(client, u["student"], s["id"], "How many times did you visit Hamza last year?")
    assert r.status_code == 200
    system = fake_ai.chat_calls[0]["system"]
    assert "Shaheen Bibi" in system and "visited only twice" in system and "plot" not in system
    assert "Judge Nazia Hameed" not in system and "Tahir Mahmood" not in system
    assert [t["persona"] for t in r.json()["ai_turns"]] == ["witness"] and r.json()["ai_turns"][0]["character"] == "aunt"
    _say(client, u["student"], s["id"], "When was your last visit?")
    history = fake_ai.chat_calls[1]["history"]
    assert [m["role"] for m in history] == ["assistant", "user", "assistant", "user"]
    assert not any("cross-examine" in m["content"] for m in history)                           # the judge's calls stay out of it


def test_the_stages_move_forward_only_and_the_order_is_one_model_call(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["student"])
    sid, hdr = s["id"], _hdr(u["student"])

    def stage(**b):
        return client.post(f"/api/v1/simulator/sessions/{sid}/stage", json=b, headers=hdr)

    w = stage(stage="witnesses", witness_id="aunt")
    assert w.status_code == 200 and [t["persona"] for t in w.json()["turns"]] == ["judge", "witness", "judge"] and not fake_ai.chat_calls
    assert stage(stage="witnesses", witness_id="aunt").status_code == 422                       # the same witness again
    assert stage(stage="witnesses", witness_id="teacher").status_code == 200                    # a different witness
    assert stage(stage="witnesses", witness_id="nobody").status_code == 404
    f = stage(stage="final_arguments")
    assert f.status_code == 200 and f.json()["stage"] == "final_arguments" and not fake_ai.chat_calls
    assert stage(stage="witnesses", witness_id="aunt").status_code == 422                       # cannot go back
    _say(client, u["student"], sid, "The welfare of the child is best served where he is settled.")
    fake_ai.chat_replies.append("JUDGE: The child shall remain with the mother. The father shall have contact every second weekend. "
                                "The reason is his settled schooling. A fourth sentence that must be cut.")
    o = stage(stage="order")
    assert o.status_code == 200, o.text
    assert len(fake_ai.chat_calls) == 2 and "Announce the court's order" in fake_ai.chat_calls[1]["system"] and "EVIDENCE HEARD" not in fake_ai.chat_calls[1]["system"]
    assert "settled" in fake_ai.chat_calls[1]["history"][0]["content"]
    turns = o.json()["turns"]
    assert [t["persona"] for t in turns] == ["reader", "judge"] and turns[1]["text"].count(".") <= 3 and "fourth" not in turns[1]["text"]
    assert _say(client, u["student"], sid, "One more thing.").status_code == 409                # the hearing is over
    assert stage(stage="final_arguments").status_code == 409


def test_a_failed_order_saves_nothing_and_can_be_asked_again(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["student"])
    fake_ai.chat_replies.append(RateLimitedError("rate"))
    url = f"/api/v1/simulator/sessions/{s['id']}/stage"
    assert client.post(url, json={"stage": "order"}, headers=_hdr(u["student"])).status_code == 503
    assert len(client.get(f"/api/v1/simulator/sessions/{s['id']}", headers=_hdr(u["student"])).json()["turns"]) == 4
    fake_ai.chat_replies.append("JUDGE: The application is dismissed for now. Both sides shall attend mediation.")
    assert client.post(url, json={"stage": "order"}, headers=_hdr(u["student"])).status_code == 200


def test_a_hearing_session_ends_with_feedback_that_marks_the_users_side(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["student"])
    _say(client, u["student"], s["id"], "My Lady, the child is settled with his mother and doing well at school.")
    r = client.post(f"/api/v1/simulator/sessions/{s['id']}/end", headers=_hdr(u["student"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["session"]["format"] == "hearing" and body["hearing"]["side"] == "a" and body["report"]["overall"] > 0
    assert body["expected"]["expected_points"]["issues_to_raise"][0].startswith("The welfare of the minor is the test")
    prompt = fake_ai.json_calls[0]["prompt"]
    assert "Counsel for the mother (Mehwish)" in prompt and "Secret facts the AI held" in prompt
    assert "school fees only twice" in prompt                                                    # the marker sees what was hidden


def test_the_party_tag_makes_the_opposing_party_speak_in_english_and_urdu():
    assert split_turns("JUDGE: Mr Kamran, where were you? OPPOSING PARTY: I was away.", "judge") == [
        ("judge", "Mr Kamran, where were you?"), ("party", "I was away.")]
    assert split_turns("جج: کامران صاحب، آپ کہاں تھے؟ فریق مخالف: میں سفر پر تھا۔", "judge") == [
        ("judge", "کامران صاحب، آپ کہاں تھے؟"), ("party", "میں سفر پر تھا۔")]


def test_hidden_facts_belong_only_to_the_opposing_party_and_witnesses_in_what_the_user_sees():
    for h in hearing.all_hearings():
        for side in hearing.SIDES:
            shown = str(hearing.brief(h, side)) + str(hearing.public_scenario(h, side)) + str(hearing.cast(h, side))
            assert not any(t in shown for t in _all_hidden_of_the_other_side(h, side)), (h["id"], side)


# ------------------------------------------------------------------ Urdu quality: glossary, Whisper path, Roman Urdu

from app.simulator import glossary_ur, stt  # noqa: E402


def test_the_glossary_has_about_150_terms_each_with_urdu_roman_and_english():
    assert 140 <= len(glossary_ur.TERMS) <= 200
    assert all(t.urdu and t.roman and t.english for t in glossary_ur.TERMS)
    urdu = {t.urdu for t in glossary_ur.TERMS}
    assert {"خلع", "نفقہ", "حق مہر", "حضانت", "طلاق", "عدت", "ولی", "نکاح نامہ"} <= urdu
    roman = {r for t in glossary_ur.TERMS for r in t.roman}
    assert {"khula", "nafaqa", "haq mehr", "hizanat", "talaq", "iddat", "wali", "nikahnama"} <= roman


def test_correction_fixes_near_misses_reports_them_and_leaves_good_text_alone():
    fixed, changes = glossary_ur.correct("میری موکلہ خولہ چاہتی ہے اور نفکہ نہیں ملا")
    assert "خلع" in fixed and "نفقہ" in fixed and {c["to"] for c in changes} == {"خلع", "نفقہ"}
    assert all({"from", "to", "score"} <= set(c) for c in changes)
    fixed, changes = glossary_ur.correct("بچے کی بھتری کے لیے حظانت ضروری ہے")
    assert "بچے کی بہتری" in fixed and "حضانت" in fixed
    good = "اس کا شوہر کام کرتا ہے اور بچہ گھر پر ہے"
    assert glossary_ur.correct(good) == (good, [])                         # nothing to fix: nothing changed
    assert glossary_ur.correct("hello world") == ("hello world", [])
    assert glossary_ur.correct("خلع", threshold=100) == ("خلع", [])


def test_the_threshold_decides_how_much_is_changed():
    text = "میری موکلہ خولہ چاہتی ہے"
    loose = glossary_ur.correct("عدالتی", threshold=50)[1]
    strict = glossary_ur.correct("عدالتی", threshold=95)[1]
    assert len(loose) >= len(strict) == 0
    assert glossary_ur.correct(text)[1]                                      # a known misspelling is fixed at the default


def test_the_whisper_prompt_is_short_and_made_of_glossary_terms():
    p = glossary_ur.whisper_prompt()
    assert len(p) < 120 and "خلع" in p and "نفقہ" in p
    assert all(t in {x.urdu for x in glossary_ur.TERMS} for t in glossary_ur.WHISPER_TERMS)


def test_roman_urdu_is_recognised_and_the_prompt_terms_lead_with_what_was_said():
    assert glossary_ur.is_roman_urdu("mehr aur nafaqa nahi diya") and not glossary_ur.is_roman_urdu("my client wants custody")
    line = glossary_ur.prompt_terms("haq mehr aur nafaqa ka masla hai")
    assert line.startswith("LEGAL TERMS") and "حق مہر" in line and "نفقہ" in line and "Roman letters" in line


def test_urdu_judge_prompts_carry_the_glossary_and_the_roman_urdu_rule_but_english_ones_do_not(api, fake_ai):
    client, u = api
    s = _start_hearing(client, u["student"], language="ur")
    _say(client, u["student"], s["id"], "mehr aur nafaqa ka masla hai, madam")
    system = fake_ai.chat_calls[0]["system"]
    assert "LEGAL TERMS" in system and "حق مہر" in system and "Roman letters" in system and "Urdu script" in system
    e = _start_hearing(client, u["student"], language="en")
    _say(client, u["student"], e["id"], "The mother wants custody.")
    assert "LEGAL TERMS" not in fake_ai.chat_calls[1]["system"]
    s2 = _start(client, u["student"], JUDGE_SCENARIO)                      # an older oral-argument judge, in Urdu
    client.patch(f"/api/v1/simulator/sessions/{s2['id']}/language", json={"language": "ur"}, headers=_hdr(u["student"]))
    _say(client, u["student"], s2["id"], "nafaqa nahi mila")
    assert "LEGAL TERMS" in fake_ai.chat_calls[2]["system"]


@pytest.fixture
def fake_whisper(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key-not-real")
    calls = []

    def call(audio, filename, language, prompt):
        calls.append({"bytes": len(audio), "filename": filename, "language": language, "prompt": prompt})
        return "میری موکلہ خولہ چاہتی ہے"
    monkeypatch.setattr(stt, "_call", call)
    return calls


def test_transcribe_route_sends_urdu_with_the_glossary_prompt_and_reports_what_it_fixed(api, fake_whisper):
    client, u = api
    url = "/api/v1/simulator/transcribe"
    files = {"file": ("speech.webm", b"\x1aE\xdf\xa3fake-audio", "audio/webm")}
    assert client.post(url, files=files, data={"language": "ur"}).status_code == 401
    assert client.post(url, files=files, data={"language": "ur"}, headers=_hdr(u["client"])).status_code == 403
    r = client.post(url, files=files, data={"language": "ur"}, headers=_hdr(u["student"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["raw"] == "میری موکلہ خولہ چاہتی ہے" and "خلع" in body["text"] and body["changes"][0]["to"] == "خلع"
    assert body["model"] == "whisper-large-v3"
    assert fake_whisper[0]["language"] == "ur" and fake_whisper[0]["prompt"] == glossary_ur.whisper_prompt()
    again = client.post(url, files=files, data={"language": "ur", "correct": "false"}, headers=_hdr(u["student"]))
    assert again.json()["text"] == again.json()["raw"] and again.json()["changes"] == []
    en = client.post(url, files=files, data={"language": "en"}, headers=_hdr(u["student"]))
    assert fake_whisper[-1]["language"] == "en" and fake_whisper[-1]["prompt"] is None and en.json()["changes"] == []


def test_transcribe_refuses_bad_audio_without_calling_whisper(api, fake_whisper):
    client, u = api
    url, h = "/api/v1/simulator/transcribe", _hdr(u["student"])
    assert client.post(url, files={"file": ("a.txt", b"x", "text/plain")}, data={"language": "ur"}, headers=h).status_code == 422
    assert client.post(url, files={"file": ("a.webm", b"", "audio/webm")}, data={"language": "ur"}, headers=h).status_code == 422
    big = b"0" * (stt.MAX_BYTES + 10)
    assert client.post(url, files={"file": ("a.webm", big, "audio/webm")}, data={"language": "ur"}, headers=h).status_code == 422
    assert client.post(url, files={"file": ("a.webm", b"x", "audio/webm")}, data={"language": "fr"}, headers=h).status_code == 422
    assert fake_whisper == []


def test_transcribe_says_plainly_when_whisper_fails_or_is_not_set_up(api, monkeypatch):
    from app.core.config import settings
    client, u = api
    url, h = "/api/v1/simulator/transcribe", _hdr(u["student"])
    files = {"file": ("a.webm", b"audio", "audio/webm")}
    monkeypatch.setattr(settings, "GROQ_API_KEY", "")
    r = client.post(url, files=files, data={"language": "ur"}, headers=h)
    assert r.status_code == 503 and r.json()["error"]["code"] == "stt_unavailable" and "GROQ_API_KEY" in r.json()["error"]["hint"]
    monkeypatch.setattr(settings, "GROQ_API_KEY", "test-key-not-real")

    def boom(*a, **k):
        raise RuntimeError("Error code: 429 rate limit")
    monkeypatch.setattr(stt, "_call", boom)
    r = client.post(url, files=files, data={"language": "ur"}, headers=h)
    assert r.status_code == 503 and "busy" in r.json()["error"]["message"] and "browser" in r.json()["error"]["hint"]


def test_a_sentence_glued_to_the_next_with_no_space_is_separated():
    assert cap_reply("Please address the point.The father travels.", "en", "witness") == "Please address the point. The father travels."
    assert cap_reply("Who looks after him?I don't remember.", "en", "witness") == "Who looks after him? I don't remember."
    assert cap_reply("e.g. 3.5 per cent. Fine.", "en", "witness") == "e.g. 3.5 per cent. Fine."
