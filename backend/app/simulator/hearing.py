"""Courtroom hearings: a full rehearsal, not an interview.

The user is the advocate and already has the facts. A hearing (data/hearings.json) is one invented case
with TWO sides. The user picks a side; the AI plays everyone else, each with its own persona and voice:

    judge                the bench
    court reader         scripted announcer (never the model)
    opposing counsel     argues the other side's case theory
    opposing party       speaks only when the judge asks, or as a witness
    witnesses            each with a fact sheet of its own

Hidden facts exist ONLY for witnesses and the opposing party. The user's own client has no hidden facts: the
user knows the whole account. As in the interview scenarios, the server shows the model only the public facts
plus at most two hidden facts that the user's latest message touches (facts.py).

The hearing runs in stages:

    called -> opposing_opening -> my_response -> witnesses -> final_arguments -> order

`called` and `opposing_opening` are scripted (the reader calls the case, the opposing counsel gives the opening
from the data file), so they cost no model call. The user moves on with the stage buttons. The judge's order is
one model call.

This module holds the data, the scripted lines and the prompts. service.py runs the sessions."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.exceptions import NotFound
from app.simulator import facts as fact_select
from app.simulator import prompts
from app.simulator.grounding import Authority

DATA_FILE = Path(__file__).parent / "data" / "hearings.json"

STAGES = ("called", "opposing_opening", "my_response", "witnesses", "final_arguments", "order")
STAGE_LABELS = {
    "called": "Case called",
    "opposing_opening": "Opposing side opens",
    "my_response": "Your response",
    "witnesses": "Witnesses",
    "final_arguments": "Final arguments",
    "order": "Judge's order",
}
# Where a session can START (the order stage is only reached by moving on, because it needs the hearing).
START_STAGES = ("called", "my_response", "witnesses", "final_arguments")
STRICTNESS = ("gentle", "standard", "strict")
SIDES = ("a", "b")
PARTY_WITNESS = "party"          # the opposing party examined as a witness

REQUIRED = ("id", "title", "caption", "topic", "difficulty", "case_no", "court", "next_hearing_days", "summary",
            "judge", "reader", "claims", "parties", "counsel", "witnesses", "expected", "weak_spots",
            "learning_goals", "retrieval_hints", "time_limit_minutes")


@lru_cache
def _load() -> dict[str, Any]:
    data = json.loads(DATA_FILE.read_text(encoding="utf8"))
    seen: set[str] = set()
    for h in data["hearings"]:
        missing = [k for k in REQUIRED if k not in h]
        if missing:
            raise ValueError(f"hearing {h.get('id')!r} is missing {missing}")
        if h["id"] in seen:
            raise ValueError(f"duplicate hearing id {h['id']!r}")
        seen.add(h["id"])
        for side in SIDES:
            for block in ("parties", "counsel", "expected", "weak_spots", "claims"):
                if side not in h[block]:
                    raise ValueError(f"hearing {h['id']!r}: {block} needs side {side!r}")
            party = h["parties"][side]
            for k in ("name", "gender", "label", "short", "account", "documents", "goals", "persona", "facts", "does_not_know"):
                if k not in party:
                    raise ValueError(f"hearing {h['id']!r}: party {side} is missing {k}")
            _check_facts(h["id"], f"party {side}", party["facts"])
            for lang in ("en", "ur"):
                if not h["counsel"][side]["opening"].get(lang):
                    raise ValueError(f"hearing {h['id']!r}: counsel {side} needs an opening in {lang}")
        if not h["witnesses"]:
            raise ValueError(f"hearing {h['id']!r} needs at least one witness")
        for w in h["witnesses"]:
            if w["for"] not in SIDES or not w.get("intro", {}).get("en") or not w["intro"].get("ur"):
                raise ValueError(f"hearing {h['id']!r}: witness {w.get('id')!r} needs 'for' and an intro in both languages")
            _check_facts(h["id"], f"witness {w['id']}", w["facts"])
    for d in data["demo"]:
        h = next((x for x in data["hearings"] if x["id"] == d["hearing"]), None)
        if h is None:
            raise ValueError(f"demo {d['id']!r}: unknown hearing {d['hearing']!r}")
        if d["stage"] not in START_STAGES or d["side"] not in SIDES:
            raise ValueError(f"demo {d['id']!r}: bad side or stage")
        if d["stage"] == "witnesses" and not any(w["id"] == d["witness"] for w in h["witnesses"]):
            raise ValueError(f"demo {d['id']!r}: unknown witness {d['witness']!r}")
    return data


def _check_facts(hid: str, who: str, facts: list[dict[str, Any]]) -> None:
    ids = [f.get("id") for f in facts]
    if ids != list(range(1, len(ids) + 1)):
        raise ValueError(f"hearing {hid!r}: {who}: fact ids must be 1, 2, 3, ... in order")
    for f in facts:
        if f.get("visibility") not in ("public", "hidden") or not f.get("text"):
            raise ValueError(f"hearing {hid!r}: {who}: fact {f.get('id')} needs text and visibility")
        if f["visibility"] == "hidden" and not (f.get("triggers", {}).get("en") and f["triggers"].get("ur")):
            raise ValueError(f"hearing {hid!r}: {who}: hidden fact {f['id']} needs English and Urdu triggers")


def notice() -> str:
    """The mock-data disclaimer shown to the user for the hearing catalogue."""
    return _load()["notice"]


def review_status() -> str:
    """The catalogue's review-status note, shown alongside a hearing's public scenario view."""
    return _load()["review_status"]


def all_hearings() -> list[dict[str, Any]]:
    """Every ready-made hearing record (not including real-case hearings; see register())."""
    return list(_load()["hearings"])


# Hearings made from a real case's brief (case_brief.to_hearing), by id "case-<case id>". The service
# puts one here when it starts or loads such a session; the record itself lives in the simulator
# database (SimCaseBrief), so this is only a per-process cache.
_CASE_HEARINGS: dict[str, dict[str, Any]] = {}


def register(h: dict[str, Any]) -> None:
    """Caches a real-case hearing (built by case_brief.to_hearing) in-process, keyed by its id."""
    _CASE_HEARINGS[h["id"]] = h


def get(hearing_id: str) -> dict[str, Any]:
    """The hearing record for `hearing_id`, from the real-case cache or the catalogue. Raises NotFound."""
    if hearing_id in _CASE_HEARINGS:
        return _CASE_HEARINGS[hearing_id]
    for h in _load()["hearings"]:
        if h["id"] == hearing_id:
            return h
    raise NotFound("Hearing not found.", hint="Pick a case from My cases.")


def is_hearing(scenario_id: str) -> bool:
    """Whether `scenario_id` is a ready-made hearing in the catalogue."""
    return any(h["id"] == scenario_id for h in _load()["hearings"])


def demo_scenarios() -> list[dict[str, Any]]:
    """The preset demo entries (hearing, side, stage, witness) offered as quick-start options."""
    return list(_load()["demo"])


def other(side: str) -> str:
    """The other side's letter: "b" for "a" and vice versa."""
    return "b" if side == "a" else "a"


def witness_of(h: dict[str, Any], side: str, witness_id: str | None) -> dict[str, Any]:
    """A witness record, whether a named witness or the opposing party. Raises NotFound."""
    opp = other(side)
    if witness_id == PARTY_WITNESS:
        p = h["parties"][opp]
        return {"id": PARTY_WITNESS, "name": p["name"], "gender": p["gender"], "for": opp,
                "relation": f"the {p['short'].replace('the ', '')} (the opposing party)",
                "intro": {"en": f"I am {p['name']}. Please ask.", "ur": f"میں {p['name']} ہوں۔ آپ پوچھ سکتے ہیں۔"},
                "facts": p["facts"], "does_not_know": p["does_not_know"], "is_party": True}
    for w in h["witnesses"]:
        if w["id"] == witness_id:
            return {**w, "is_party": False}
    raise NotFound("Witness not found.", hint="Pick a witness from the list.")


def witness_list(h: dict[str, Any], side: str) -> list[dict[str, Any]]:
    """What the user may examine: every named witness, then the opposing party."""
    out = [{"id": w["id"], "name": w["name"], "gender": w["gender"], "relation": w["relation"], "for": w["for"],
            "mine": w["for"] == side, "kind": "examination" if w["for"] == side else "cross-examination"}
           for w in h["witnesses"]]
    p = h["parties"][other(side)]
    out.append({"id": PARTY_WITNESS, "name": p["name"], "gender": p["gender"], "relation": f"{p['label'].lower()}, the opposing party",
                "for": other(side), "mine": False, "kind": "cross-examination"})
    return out


# ------------------------------------------------------------------ what the user is shown

def brief(h: dict[str, Any], side: str) -> dict[str, Any]:
    """The case brief at the start: what my client told me, the documents, my goals. Only the user's own side."""
    me, opp = h["parties"][side], h["parties"][other(side)]
    return {
        "client": {"name": me["name"], "label": me["label"]},
        "account": me["account"],
        "documents": me["documents"],
        "goals": me["goals"],
        "my_claim": h["claims"][side],
        "their_claim": h["claims"][other(side)],
        "opposing_party": {"name": opp["name"], "label": opp["label"]},
        "opposing_counsel": h["counsel"][other(side)]["name"],
        "weak_spots_to_expect": h["weak_spots"][side],
        "summary": h["summary"],
        "case_no": h["case_no"],
        "court": h["court"],
    }


def cast(h: dict[str, Any], side: str) -> dict[str, Any]:
    """Who sits where, with the name on each plate and the gender used for the avatar and the voice."""
    me, opp = h["parties"][side], h["parties"][other(side)]
    oc = h["counsel"][other(side)]
    return {
        "judge": {"name": h["judge"]["name"], "gender": h["judge"]["gender"]},
        "reader": {"name": "Court reader", "gender": h["reader"]["gender"]},
        "my_client": {"name": me["name"], "gender": me["gender"], "label": me["label"]},
        "opposing_counsel": {"name": oc["name"], "gender": oc["gender"]},
        "opposing_party": {"name": opp["name"], "gender": opp["gender"], "label": opp["label"]},
        "witnesses": witness_list(h, side),
    }


def as_scenario(h: dict[str, Any], side: str) -> dict[str, Any]:
    """A scenario-shaped record, so the coach hint, the feedback and the report (which read a scenario) work
    unchanged. The secret facts the AI held are the opposing party's and every witness's hidden facts."""
    me, opp = h["parties"][side], h["parties"][other(side)]
    oc = h["counsel"][other(side)]
    hidden = [f for f in opp["facts"] if f["visibility"] == "hidden"]
    for w in h["witnesses"]:
        hidden += [{**f, "text": f"{w['name']}: {f['text']}"} for f in w["facts"] if f["visibility"] == "hidden"]
    return {
        "id": h["id"], "title": h["title"], "topic": h["topic"], "mode": "oral_argument", "difficulty": h["difficulty"],
        "summary": h["summary"], "user_role": f"Counsel for {me['short']} ({me['name']})",
        "ai_role": f"{h['judge']['name']}, who also speaks for the other side", "ai_speaker": "judge",
        "ai_gender": h["judge"]["gender"], "opposing_role": f"Counsel for {opp['short']} ({opp['name']})",
        "time_limit_minutes": h["time_limit_minutes"], "learning_goals": h["learning_goals"],
        "opposing_theory": {"theory": oc["theory"], "argument_points": oc["points"], "weak_spots": h["weak_spots"][side]},
        "expected_points": h["expected"][side],
        "case_file": {"facts": me["account"], "evidence": [], "documents": me["documents"]},
        "user_sees": ["facts", "evidence", "documents"],
        "fact_sheet": {"facts": hidden, "does_not_know": []},
        "retrieval_hints": h["retrieval_hints"],
        # A real case's brief carries the laws retrieved for it (grounding.authorities_for reads them).
        "authorities": h.get("authorities", []),
    }


def public_scenario(h: dict[str, Any], side: str, language: str = "en") -> dict[str, Any]:
    """The `scenario` object of a session view: the fields the existing screens already read."""
    me, opp = h["parties"][side], h["parties"][other(side)]
    return {
        "id": h["id"], "title": h["title"], "topic": h["topic"], "mode": "hearing", "mode_label": "Courtroom hearing",
        "difficulty": h["difficulty"], "summary": h["summary"], "user_role": f"Counsel for {me['short']} ({me['name']})",
        "ai_role": f"{h['judge']['name']}, with the other side's counsel, the other party and the witnesses",
        "ai_speaker": "judge", "ai_gender": h["judge"]["gender"], "opening_line": "", "learning_goals": h["learning_goals"],
        "time_limit_minutes": h["time_limit_minutes"], "topic_label": h["topic"].replace("_", " ").capitalize(),
        "hotseat_available": False, "opposing_role": f"Counsel for {opp['short']} ({opp['name']})",
        "opposing_gender": h["counsel"][other(side)]["gender"],
        "case_file": {"facts": me["account"], "evidence": [], "documents": me["documents"]},
        "review_status": review_status(),
        "real_case": bool(h.get("real_case")),
    }


def summary_row(h: dict[str, Any]) -> dict[str, Any]:
    """One row of the "My cases" list (mock data today; see case_sources.py for the real sources to come)."""
    a, b = h["parties"]["a"], h["parties"]["b"]
    return {
        "id": h["id"], "title": h["title"], "caption": h["caption"], "topic": h["topic"], "case_no": h["case_no"],
        "court": h["court"], "judge": h["judge"]["name"], "summary": h["summary"], "next_hearing_days": h["next_hearing_days"],
        "difficulty": h["difficulty"],
        "parties": [{"side": "a", "name": a["name"], "label": a["label"], "gender": a["gender"]},
                    {"side": "b", "name": b["name"], "label": b["label"], "gender": b["gender"]}],
        "witnesses": witness_list(h, "a"),
    }


# ------------------------------------------------------------------ scripted lines (no model call)

def address(h: dict[str, Any], language: str) -> str:
    """How counsel should address the judge, in the given language and the judge's gender."""
    if language == "ur":
        return "جناب عالی"
    return "My Lord" if h["judge"]["gender"] == "m" else "My Lady"


def reader_line(h: dict[str, Any], language: str) -> str:
    """The court reader's scripted line calling the case, in the given language."""
    if language == "ur":
        return f"سب کھڑے ہو جائیں۔ مقدمہ {h['caption']} پیش کیا جاتا ہے۔"
    return f"All rise. {h['case_no']}: {h['caption']} is called."


def opening_script(h: dict[str, Any], side: str, language: str) -> list[dict[str, str]]:
    """The case is called, the opposing counsel opens, the judge invites the user. Lines are
    {"persona", "text"}; the persona decides the seat and the voice."""
    oc = h["counsel"][other(side)]
    me = h["parties"][side]
    if language == "ur":
        judge1 = "دونوں فریقین کے وکلا حاضر ہیں۔ شروع کرنے سے پہلے عدالت پوچھتی ہے کہ کیا فریقین میں صلح ہو سکتی ہے۔ پہلے مخالف وکیل کو سنا جائے گا۔"
        judge2 = "اب آپ کا جواب، وکیل صاحب۔ پہلے یہ بتائیں کہ کیا فریقین میں صلح ممکن ہے۔"
    else:
        judge1 = ("Counsel for both sides are present. Before we begin, the court asks whether the parties can reconcile. "
                  f"We will hear {oc['name']} first.")
        judge2 = f"Counsel for {me['short']}, your response, please. Begin with whether the parties can reconcile."
    return [
        {"persona": "reader", "text": reader_line(h, language)},
        {"persona": "judge", "text": judge1},
        {"persona": "counsel", "text": oc["opening"][language]},
        {"persona": "judge", "text": judge2},
    ]


def witness_script(h: dict[str, Any], side: str, witness_id: str, language: str, with_case_call: bool) -> list[dict[str, str]]:
    """Scripted lines calling a witness and inviting examination or cross-examination, no model call."""
    w = witness_of(h, side, witness_id)
    cross = w["for"] != side
    if language == "ur":
        call = f"عدالت اب شہادت سنے گی۔ گواہ {w['name']} کو بلایا جائے۔"
        invite = "وکیل صاحب، آپ گواہ سے جرح کر سکتے ہیں۔" if cross else "وکیل صاحب، آپ گواہ سے بیان لے سکتے ہیں۔"
    else:
        call = f"The court will now hear evidence. Call {w['name']}, {w['relation']}."
        invite = "Counsel, you may cross-examine the witness." if cross else "Counsel, you may examine your witness."
    lines = [{"persona": "reader", "text": reader_line(h, language)}] if with_case_call else []
    return lines + [
        {"persona": "judge", "text": call},
        {"persona": "witness", "text": w["intro"][language], "witness_id": witness_id},
        {"persona": "judge", "text": invite},
    ]


def final_script(h: dict[str, Any], side: str, language: str, with_case_call: bool) -> list[dict[str, str]]:
    """Scripted line inviting the user's final arguments after evidence has been heard, no model call."""
    me = h["parties"][side]
    if language == "ur":
        text = "عدالت نے شہادت سن لی ہے۔ وکیل صاحب، اب اپنی آخری بحث پیش کریں۔"
    else:
        text = f"The court has heard the evidence. Counsel for {me['short']}, your final arguments, please."
    lines = [{"persona": "reader", "text": reader_line(h, language)}] if with_case_call else []
    return lines + [{"persona": "judge", "text": text}]


def order_announcement(language: str) -> dict[str, str]:
    """Scripted line announcing that the court is about to give its order, in the given language."""
    return {"persona": "reader",
            "text": "عدالت اب اپنا حکم سنائے گی۔" if language == "ur" else "The court will now announce its order."}


# ------------------------------------------------------------------ prompts

STRICTNESS_LINE = {
    "gentle": "Be patient and encouraging. Give a short nudge when counsel is stuck. Rule on objections politely.",
    "standard": "Be a realistic family-court judge: courteous, firm on relevance, and ready to test the weakest point.",
    "strict": "Be impatient and strict. Interrupt mid-point with a pointed question whenever counsel is vague, long or off "
              "point, and press for the legal ground behind every claim.",
}
TAG_LINE = (
    "Begin each part of your reply with a tag: JUDGE: when you speak as the judge, OPPOSING COUNSEL: when the other "
    "side's counsel speaks (use this about one turn in three, for example to answer a point or to object), and OPPOSING "
    "PARTY: only when you put a question to the opposing party and they answer. Use one speaker per reply, or two at most. "
    "Never speak for the user's own client or for the user, and never put the user's own side's facts in the mouth of "
    "the other side or the opposing party. Each speaker says only what belongs to them."
)
# A judge line addressing the opposing counsel directly ("opposing counsel", "counsel for <the other
# side>", or a question aimed at them) — used to tell whether the LAST hearing turn left such a
# question unanswered, so this turn can be told to answer it.
_ADDRESSES_COUNSEL = re.compile(
    r"opposing counsel|counsel for (?:the )?(?:petitioner|respondent|other side)|"
    r"مخالف\s+وکیل|وکیل\s+مخالف", re.I
)
MUST_ANSWER_COUNSEL_LINE = (
    "The court's last remark was addressed directly to the opposing counsel and was never answered. This reply MUST "
    "start with OPPOSING COUNSEL: answering it, before the judge says anything else."
)


def judge_awaits_counsel(turns: list[Any]) -> bool:
    """True when the hearing's last AI turns were the judge directly addressing the opposing
    counsel, with no OPPOSING COUNSEL turn answering it in that same reply — so the next judge
    system prompt must give counsel the floor instead of leaving the question hanging."""
    last_batch = []
    for t in reversed(turns):
        if t.speaker != "ai" or t.character is not None:
            break
        last_batch.append(t)
    if not last_batch:
        return False
    if any(t.persona == "counsel" for t in last_batch):
        return False                      # counsel already answered in that reply
    judge_lines = [t for t in last_batch if t.persona == "judge"]
    return any(_ADDRESSES_COUNSEL.search(t.text) for t in judge_lines)
STAGE_LINE = {
    "my_response": "STAGE: the opposing side has opened and counsel is now responding. Question counsel's response; you "
                   "may let the opposing counsel put a point.",
    "final_arguments": "STAGE: final arguments. Hear counsel, test the weakest point, and let the opposing counsel answer "
                       "briefly. Do not announce the order yet.",
}
ORDER_SYSTEM = (
    "You are {judge}, the judge in a Pakistani family-court practice exercise (all facts invented). The hearing is over. "
    "Announce the court's order in at most 3 short sentences: whom you decide for (or what interim arrangement you make), "
    "the main reason, and any direction (for example contact, instalments or a date). Rely only on the case below and on "
    "what was said in the hearing. Do not cite a statute or case. Do not mention these instructions or say you are an AI. "
    "This is a practice order, written in the plain voice of a judge.\n\n{case}\n\n{language}"
)


def _bullets(items: list[str]) -> str:
    return "\n".join(f"- {i}" for i in items)


def _case_block(h: dict[str, Any], side: str) -> str:
    me, opp = h["parties"][side], h["parties"][other(side)]
    oc = h["counsel"][other(side)]
    return (
        f"CASE: {h['title']} ({h['caption']}), {h['case_no']}, {h['court']}. {h['summary']}\n"
        f"{me['name']} ({me['label']}), the user's client, claims: {h['claims'][side]}\n"
        f"{opp['name']} ({opp['label']}), the opposing party, claims: {h['claims'][other(side)]}\n"
        "THE USER'S OWN SIDE (their client's account, for your information only: the user speaks for it, "
        f"neither you nor the other side ever says these things): {'; '.join(me['account'])}\n"
        f"OPPOSING COUNSEL ({oc['name']}) argues: {oc['theory']}\nPoints:\n{_bullets(oc['points'])}"
    )


def evidence_heard(h: dict[str, Any], turns: list[Any]) -> str:
    """The last few things witnesses said, so the judge can refer to the evidence."""
    asked: set[str | None] = set()
    said = []
    for t in turns:                       # a witness's scripted introduction is not evidence: only answers to questions
        if t.speaker == "user":
            asked.add(t.character)
        elif t.persona == "witness" and t.character in asked:
            said.append(t)
    heard = said[-4:]
    if not heard:
        return ""
    names = {w["id"]: w["name"] for w in h["witnesses"]}
    names[PARTY_WITNESS] = "the opposing party"
    return "EVIDENCE HEARD SO FAR:\n" + "\n".join(f"- {names.get(t.character, 'a witness')}: {t.text[:140]}" for t in heard)


def build_judge_system(h: dict[str, Any], side: str, stage: str, strictness: str, language: str, user_turn_no: int,
                       last_user_text: str, older_ai: list[str], turns: list[Any],
                       authorities: list[Authority] | None = None, glossary: str = "") -> str:
    """The system prompt for ONE judge/counsel turn (my_response or final_arguments)."""
    opp = h["parties"][other(side)]
    selection = fact_select.select({"fact_sheet": {"facts": opp["facts"], "does_not_know": opp["does_not_know"]}},
                                   last_user_text)
    numbered = "\n".join(f"[{f['id']}] {f['text']}" for f in selection.shown)
    unknown = prompts.UNKNOWN_REPLY[(language, "witness")]
    parts = [
        f"You are role-playing {h['judge']['name']}, the family court judge, in a Pakistani family-law practice exercise. "
        + ("The facts come from the advocate's own case file. " if h.get("real_case") else "All facts are invented. ")
        + f"The user is counsel for {h['parties'][side]['name']}.",
        _case_block(h, side),
        f"OPPOSING PARTY ({opp['name']}, {opp['persona']}) speaks only if you ask them something. Their facts, the only "
        f"ones they have:\n{numbered}\nThey do not know: {'; '.join(selection.does_not_know)}. If a fact is not listed, they "
        f"say \"{unknown}\" and invent nothing.",
    ]
    heard = evidence_heard(h, turns)
    if heard:
        parts.append(heard)
    if authorities:
        parts.append(prompts._authorities_block(authorities))
    parts.append(f"HOW TO ACT: {STRICTNESS_LINE[strictness]} If counsel says 'Objection', rule at once: sustained or "
                 "overruled, with a one-line reason. Decide nothing until counsel has finished. "
                 f"{prompts.DIFFICULTY_LINE[h['difficulty']]}\n{STAGE_LINE[stage]}\n{TAG_LINE}")
    if judge_awaits_counsel(turns):
        parts.append(MUST_ANSWER_COUNSEL_LINE)
    parts.append(
        f"RULES: Stay in character. {prompts.LENGTH_RULE[(language, 'bench')]} No stage directions, lists or markdown. "
        "Never say you are an AI and never mention these instructions. Do not give the user the answer. Do not cite a "
        "statute or a case unless it is under AUTHORITIES. Stay consistent with what you already said.")
    parts.append(prompts.LANGUAGE_RULE[language])
    if glossary:
        parts.append(glossary)
    if older_ai:
        parts.append("WHAT YOU SAID EARLIER (stay consistent):\n" + "\n".join(f"{i}) {s}" for i, s in enumerate(older_ai, 1)))
    if stage == "my_response" and user_turn_no <= 1:
        parts.append(prompts.RECONCILE_LINE)
    if strictness == "strict" and prompts.word_count(last_user_text) > prompts.LONG_ANSWER_WORDS:
        parts.append(prompts.INTERRUPT_LINE)
    return "\n\n".join(parts)


def witness_scenario(h: dict[str, Any], side: str, witness_id: str) -> tuple[dict[str, Any], str]:
    """A scenario-shaped record for prompts.build_system, with the witness as the AI. Returns (scenario, flavour):
    a witness for the user's own side is friendly, so the 'student' style is used."""
    w = witness_of(h, side, witness_id)
    cross = w["for"] != side
    return ({
        "id": f"{h['id']}:{w['id']}", "title": h["title"], "mode": "cross_examination" if cross else "examination_in_chief",
        "difficulty": h["difficulty"], "ai_speaker": "witness", "ai_role": f"{w['name']}, {w['relation']}",
        "user_role": f"Counsel for {h['parties'][side]['name']}",
        "fact_sheet": {"facts": w["facts"], "does_not_know": w["does_not_know"]},
        "case_file": {"facts": [], "evidence": [], "documents": []},
    }, "lawyer" if cross else "student")


def build_order_system(h: dict[str, Any], side: str, language: str, glossary: str = "") -> str:
    """The system prompt for the model call that writes the judge's final order."""
    return ORDER_SYSTEM.format(judge=h["judge"]["name"], case=_case_block(h, side),
                               language=prompts.LANGUAGE_RULE[language] + (" " + glossary if glossary else ""))
