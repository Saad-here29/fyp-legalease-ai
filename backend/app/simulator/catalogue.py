"""The scenario catalogue: invented mock data in data/scenarios.json.

Only the PUBLIC fields ever leave the server. The persona, the hidden facts
and the traps stay on the server: they are the AI's secrets, and the
feedback call uses them to say what the user missed.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.exceptions import NotFound

DATA_FILE = Path(__file__).parent / "data" / "scenarios.json"

AREAS = ("civil", "criminal", "commercial", "family", "evidence", "drafting")
MODES = ("cross_examination", "oral_argument", "client_interview", "objections_drill", "dictated_drafting")
DIFFICULTIES = ("easy", "medium", "hard")
SPEAKERS = ("judge", "witness", "client", "counsel")

REQUIRED = (
    "id", "title", "area", "mode", "difficulty", "summary", "facts", "user_role", "ai_role",
    "ai_speaker", "ai_persona", "opening_line", "hidden_facts", "traps", "learning_goals",
    "time_limit_minutes",
)
PUBLIC = (
    "id", "title", "area", "mode", "difficulty", "summary", "facts", "user_role", "ai_role",
    "ai_speaker", "opening_line", "learning_goals", "time_limit_minutes",
)

MODE_LABELS = {
    "cross_examination": "Cross-examination",
    "oral_argument": "Oral argument before a judge",
    "client_interview": "Client interview",
    "objections_drill": "Objections drill",
    "dictated_drafting": "Dictated drafting",
}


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
        for key, allowed in (("area", AREAS), ("mode", MODES), ("difficulty", DIFFICULTIES),
                             ("ai_speaker", SPEAKERS)):
            if s[key] not in allowed:
                raise ValueError(f"scenario {s['id']!r}: {key}={s[key]!r} is not one of {allowed}")
    return data


def notice() -> str:
    return _load()["review_status"]


def all_scenarios() -> list[dict[str, Any]]:
    return list(_load()["scenarios"])


def get(scenario_id: str) -> dict[str, Any]:
    for s in _load()["scenarios"]:
        if s["id"] == scenario_id:
            return s
    raise NotFound("Scenario not found.", hint="Pick a scenario from the library.")


def public(s: dict[str, Any]) -> dict[str, Any]:
    out = {k: s[k] for k in PUBLIC}
    out["mode_label"] = MODE_LABELS[s["mode"]]
    out["review_status"] = notice()
    return out


def search(area: str | None = None, mode: str | None = None, difficulty: str | None = None,
           q: str | None = None) -> list[dict[str, Any]]:
    needle = (q or "").strip().lower()
    out = []
    for s in all_scenarios():
        if area and s["area"] != area:
            continue
        if mode and s["mode"] != mode:
            continue
        if difficulty and s["difficulty"] != difficulty:
            continue
        if needle and needle not in f"{s['title']} {s['summary']} {s['ai_role']} {s['user_role']}".lower():
            continue
        out.append(public(s))
    return out
