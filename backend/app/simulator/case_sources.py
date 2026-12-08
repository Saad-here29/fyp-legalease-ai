"""Where the cases in "My cases" come from.

TODAY: MOCK DATA. The three cases are invented hearings from data/hearings.json, with an invented next-hearing
date ("in N days"). Nothing here reads a real case, document or law.

LATER (the plug-in points, not built yet; each is a function this module will call instead of the mock):

    cases        the user's real cases from Case Management        -> replace `_mock_cases`
    documents    the case's real documents from Document Analysis   -> brief.documents in hearing.brief()
    authorities  laws and judgments from the knowledge base (FAISS)  -> grounding.authorities_for()
                 (the hearing prompts already have a slot for "AUTHORITIES"; it is empty today)

Keep the shape returned by list_cases(): the screen reads only that."""

from __future__ import annotations

from typing import Any

from app.simulator import hearing

PLUGINS = [
    {"id": "case_management", "label": "Real cases", "from": "Case Management", "status": "not connected",
     "note": "Titles, parties and the next hearing date will come from your cases."},
    {"id": "document_analysis", "label": "Case documents", "from": "Document Analysis", "status": "not connected",
     "note": "The brief's documents will be the case's analysed documents."},
    {"id": "knowledge_base", "label": "Laws and judgments", "from": "the knowledge base", "status": "not connected",
     "note": "The judge and the opposing counsel will cite real provisions and judgments."},
]


def _mock_cases() -> list[dict[str, Any]]:
    return [hearing.summary_row(h) for h in hearing.all_hearings()]


def list_cases(flavour: str) -> dict[str, Any]:
    """The mock "My cases" list for the practice picker screen, plus the plug-in notices and hearing options."""
    return {
        "mock": True,
        "notice": "These are MOCK cases for practice. They are not your real cases.",
        "items": _mock_cases(),
        "plugins": PLUGINS,
        "sides": {"a": "The first party named", "b": "The second party named"},
        "stages": [{"id": "called", "label": "The whole hearing, from the case being called"},
                   {"id": "witnesses", "label": "Examine a witness"},
                   {"id": "final_arguments", "label": "Final arguments"}],
        "strictness": [{"id": "gentle", "label": "Gentle"}, {"id": "standard", "label": "Standard"},
                       {"id": "strict", "label": "Strict"}],
        "default_strictness": "strict" if flavour == "lawyer" else "gentle",
        "demo": hearing.demo_scenarios(),
    }
