"""GROUNDING HOOK: where the judge and the opposing lawyer will later cite real law.

>>> PARTLY CONNECTED. A hearing from a real case's brief (case_brief.py) brings
the family-law sections retrieved for that case; authorities_for() returns
those. Ready-made scenarios still get an empty list. <<<

For ready-made scenarios the simulator invents no law: the AI is told never to
cite a statute or a case, and what it says comes only from the scenario's own
file and fact sheet.

A later "grounded" version will fill this in. The plan, so the place is not
lost:

  1. Take the scenario's `retrieval_hints` and the advocate's last answer.
  2. Search the knowledge base (app/kb: hybrid search over statute sections,
     plus the judgments index with JUDGMENTS_V2) with those words.
  3. Return the best few passages as Authority objects, each with the Act and
     section (or the case name, court and paragraph) and the passage text.
  4. prompts.build_system() already puts them into the prompt of the JUDGE and
     the OPPOSING COUNSEL (never the witness or the client) under
     "AUTHORITIES", and tells them to cite only those.
  5. Run app/ai/citation_check on the reply, as the chat does, so a section the
     model made up is flagged.

Until then nothing calls the knowledge base, so a session needs no index.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Authority:
    """A law or judgment passage the judge or opposing counsel may cite in a turn."""

    kind: str          # "statute" or "judgment"
    citation: str      # "Muslim Family Laws Ordinance, 1961, s.7" or "Case name (Court, year), para N"
    text: str          # the passage, already trimmed


# Roles that may cite authorities. The witness and the client never do.
CITING_ROLES = ("judge", "counsel")


def authorities_for(scenario: dict[str, Any], last_user_text: str) -> list[Authority]:
    """Laws and judgments the judge and the opposing lawyer may cite this turn.

    A hearing built from a REAL case's brief (case_brief.py) carries the family-law sections that
    were retrieved for that case, and only those are returned. Ready-made scenarios carry none.

    >>> PLACE FOR THE PER-TURN KNOWLEDGE-BASE CALL (see the module docstring). <<<
    """
    return [Authority(kind=a.get("kind", "statute"), citation=a["citation"], text=a["text"])
            for a in scenario.get("authorities") or [] if a.get("citation") and a.get("text")]
