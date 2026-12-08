"""The scenario catalogue: invented FAMILY-LAW mock data in data/scenarios.json.

Each scenario is built so that a later version can ground it in the knowledge
base:

    case_file         facts, evidence list, documents (what exists in the case)
    fact_sheet        what the client or witness (or the judge, from the file)
                      knows, as numbered facts marked public or hidden. A hidden
                      fact has trigger topics (English and Urdu). Each turn the
                      server shows the model only the public facts plus at most two
                      hidden facts whose triggers match the user's message
                      (facts.py); the rest never reach the model. "does_not_know"
                      lists what the character cannot say. The AI answers ONLY from
                      what it is shown, else "I don't remember".
    opposing_theory   the other side's case theory and argument points
    expected_points   issues to raise, questions to ask, laws to cite (scoring)
    retrieval_hints   search phrases a later version will send to the knowledge
                      base. UNUSED today (see app/simulator/grounding.py)

Only the PUBLIC fields ever leave the server. The persona, the fact sheet, the
opposing theory and the expected points stay on the server while a session
runs; the expected points are shown in the feedback report afterwards."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.exceptions import NotFound

DATA_FILE = Path(__file__).parent / "data" / "scenarios.json"

TOPIC_LABELS = {
    "khula_dissolution": "Khula and dissolution",
    "maintenance": "Maintenance",
    "custody_guardianship": "Custody and guardianship",
    "dower_dowry": "Dower and dowry",
    "talaq": "Talaq procedure",
    "second_marriage": "Second marriage",
    "inheritance": "Inheritance",
    "restitution_conjugal_rights": "Restitution of conjugal rights",
}
TOPICS = tuple(TOPIC_LABELS)
MODE_LABELS = {
    "client_interview": "Client interview",
    "cross_examination": "Cross-examination",
    "oral_argument": "Oral argument before a judge",
}
MODES = tuple(MODE_LABELS)
DIFFICULTIES = ("easy", "medium", "hard")
SPEAKERS = ("judge", "witness", "client", "counsel")
LANGUAGES = ("en", "ur")

REQUIRED = (
    "id", "title", "topic", "mode", "difficulty", "summary", "user_role", "ai_role", "ai_speaker",
    "opening_line", "opening_line_ur", "time_limit_minutes", "user_sees", "case_file", "fact_sheet", "ai_gender",
    "opposing_theory", "expected_points", "learning_goals", "retrieval_hints",
)
NESTED = {
    "case_file": ("facts", "evidence", "documents"),
    "fact_sheet": ("facts", "does_not_know"),
    "opposing_theory": ("theory", "argument_points", "weak_spots"),
    "expected_points": ("issues_to_raise", "questions_to_ask", "laws_to_cite"),
}
PUBLIC = (
    "id", "title", "topic", "mode", "difficulty", "summary", "user_role", "ai_role", "ai_speaker", "ai_gender",
    "opening_line", "learning_goals", "time_limit_minutes",
)


@lru_cache
def _load() -> dict[str, Any]:
    data = json.loads(DATA_FILE.read_text(encoding="utf8"))
    seen: set[str] = set()
    for s in data["scenarios"]:
        missing = [k for k in REQUIRED if k not in s]
        if missing:
            raise ValueError(f"scenario {s.get('id')!r} is missing {missing}")
        if s["id"] in seen:
            raise ValueError(f"duplicate scenario id {s['id']!r}")
        seen.add(s["id"])
        for key, allowed in (("topic", TOPICS), ("mode", MODES), ("difficulty", DIFFICULTIES),
                             ("ai_speaker", SPEAKERS)):
            if s[key] not in allowed:
                raise ValueError(f"scenario {s['id']!r}: {key}={s[key]!r} is not one of {allowed}")
        for block, keys in NESTED.items():
            bad = [k for k in keys if k not in s[block]]
            if bad:
                raise ValueError(f"scenario {s['id']!r}: {block} is missing {bad}")
        _check_facts(s)
        if s["mode"] == "oral_argument" and not s.get("opposing_role"):
            raise ValueError(f"scenario {s['id']!r}: a hearing needs an opposing_role (for two-lawyer mode)")
        if not set(s["user_sees"]) <= set(NESTED["case_file"]):
            raise ValueError(f"scenario {s['id']!r}: user_sees must name case_file keys")
    return data


def _check_facts(s: dict[str, Any]) -> None:
    sheet = s["fact_sheet"]
    ids = [f.get("id") for f in sheet["facts"]]
    if ids != list(range(1, len(ids) + 1)):
        raise ValueError(f"scenario {s['id']!r}: fact ids must be 1, 2, 3, ... in order")
    if not sheet["does_not_know"]:
        raise ValueError(f"scenario {s['id']!r}: does_not_know is empty")
    for f in sheet["facts"]:
        if f.get("visibility") not in ("public", "hidden") or not f.get("text"):
            raise ValueError(f"scenario {s['id']!r}: fact {f.get('id')} needs text and visibility")
        if f["visibility"] == "hidden":
            trig = f.get("triggers") or {}
            if not trig.get("en") or not trig.get("ur"):
                raise ValueError(f"scenario {s['id']!r}: hidden fact {f['id']} needs English and Urdu triggers")
    if not any(f["visibility"] == "public" for f in sheet["facts"]):
        raise ValueError(f"scenario {s['id']!r}: no public fact")


def notice() -> str:
    """The catalogue-wide review status note (e.g. mock-data disclaimer) shown to the user."""
    return _load()["review_status"]


def all_scenarios() -> list[dict[str, Any]]:
    """Every scenario in the catalogue, full records (server-side use only)."""
    return list(_load()["scenarios"])


def get(scenario_id: str) -> dict[str, Any]:
    """The full scenario record for `scenario_id`, or raises NotFound if it does not exist."""
    for s in _load()["scenarios"]:
        if s["id"] == scenario_id:
            return s
    raise NotFound("Scenario not found.", hint="Pick a scenario from the library.")


def opening_line(s: dict[str, Any], language: str) -> str:
    """The scenario's opening line in Urdu if `language` is "ur", else in English."""
    return s["opening_line_ur"] if language == "ur" else s["opening_line"]


def public(s: dict[str, Any]) -> dict[str, Any]:
    """What the user may see before and during a session. Of the case file only
    the parts named in user_sees (in an interview the client has not shown you her
    papers yet)."""
    out = {k: s[k] for k in PUBLIC}
    out["topic_label"] = TOPIC_LABELS[s["topic"]]
    out["hotseat_available"] = s["mode"] == "oral_argument"          # two lawyers at one laptop
    if out["hotseat_available"]:
        out["opposing_role"] = s["opposing_role"]
        out["opposing_gender"] = s.get("opposing_gender", "m")
    out["mode_label"] = MODE_LABELS[s["mode"]]
    out["case_file"] = {k: s["case_file"][k] for k in s["user_sees"]}
    out["review_status"] = notice()
    return out


def reveal(s: dict[str, Any]) -> dict[str, Any]:
    """What is shown only AFTER a session ends, in the feedback report."""
    return {"expected_points": s["expected_points"], "case_file": s["case_file"]}


def search(topic: str | None = None, mode: str | None = None, difficulty: str | None = None,
           q: str | None = None) -> list[dict[str, Any]]:
    """Public scenario views filtered by topic/mode/difficulty and a free-text match on title/summary/roles."""
    needle = (q or "").strip().lower()
    out = []
    for s in all_scenarios():
        if topic and s["topic"] != topic:
            continue
        if mode and s["mode"] != mode:
            continue
        if difficulty and s["difficulty"] != difficulty:
            continue
        if needle and needle not in f"{s['title']} {s['summary']} {s['ai_role']} {s['user_role']}".lower():
            continue
        out.append(public(s))
    return out
