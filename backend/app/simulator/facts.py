"""Which facts the model may see on THIS turn.

A fact sheet is a numbered list of facts, each public or hidden. A hidden fact
has trigger topics (English and Urdu words or phrases). The model is never given
the whole sheet: each turn the server picks, locally and with no model call,

    all the public facts
    + at most MAX_HIDDEN_PER_TURN hidden facts whose triggers match the user's
      latest message (the ones with the most matching triggers first)

and only those go into the prompt. Every other hidden fact stays on the server,
so the model cannot leak what it was never shown. What the character is told it
does not know (does_not_know) is listed separately.

Matching is plain text matching: English triggers match at the start of a word
("visit" also matches "visited"), Urdu triggers match anywhere in the text after
the common letter variants are made the same."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

MAX_HIDDEN_PER_TURN = 2

# Arabic letters that Urdu keyboards and speech recognition may produce in place of the Urdu ones.
_URDU_VARIANTS = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ە": "ہ", "ه": "ہ", "ۃ": "ہ"})
_DIACRITICS = re.compile("[ً-ٰٟۖ-ۭ]")
_HAS_LATIN = re.compile(r"[a-z]")


def normalise(text: str) -> str:
    """Lowercases, folds Urdu letter variants and diacritics, and collapses punctuation and whitespace."""
    t = (text or "").lower().translate(_URDU_VARIANTS)
    t = _DIACRITICS.sub("", t)
    t = re.sub(r"[^\w\s'-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def trigger_matches(trigger: str, text: str) -> bool:
    """`text` must already be normalised."""
    trig = normalise(trigger)
    if not trig:
        return False
    if _HAS_LATIN.search(trig):
        return re.search(r"(?<!\w)" + re.escape(trig), text) is not None
    return trig in text


@dataclass(frozen=True)
class Selection:
    """The facts chosen for one turn: all public facts plus the hidden facts triggered this turn."""

    public: list[dict[str, Any]]
    hidden: list[dict[str, Any]]          # at most MAX_HIDDEN_PER_TURN, strongest match first
    does_not_know: list[str]

    @property
    def shown(self) -> list[dict[str, Any]]:
        """Public and triggered hidden facts together, in the order to show the model."""
        return self.public + self.hidden


def hidden_facts(scenario: dict[str, Any]) -> list[dict[str, Any]]:
    """The scenario's hidden facts (the ones never shown unless a trigger matches)."""
    return [f for f in scenario["fact_sheet"]["facts"] if f["visibility"] == "hidden"]


def select(scenario: dict[str, Any], user_text: str, max_hidden: int = MAX_HIDDEN_PER_TURN) -> Selection:
    """Picks all public facts plus up to `max_hidden` hidden facts whose triggers match `user_text`."""
    sheet = scenario["fact_sheet"]
    text = normalise(user_text)
    scored = []
    for order, fact in enumerate(hidden_facts(scenario)):
        triggers = fact["triggers"]["en"] + fact["triggers"]["ur"]
        score = sum(1 for t in triggers if trigger_matches(t, text))
        if score:
            scored.append((-score, order, fact))
    # A hidden fact reaches the AI only when the student's question hits its triggers:
    # most trigger hits first, ties keep the scenario's order, so the reveal is deterministic.
    scored.sort(key=lambda x: (x[0], x[1]))
    return Selection(
        public=[f for f in sheet["facts"] if f["visibility"] == "public"],
        hidden=[f for _s, _o, f in scored[:max_hidden]],
        does_not_know=list(sheet["does_not_know"]),
    )
