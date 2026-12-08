"""LegalEase AI Chat — Pakistani-law-scoped RAG assistant (Task 3 spec).

Pipeline (Final Report Algorithm 5):
    1. Embed the user query with the same multilingual model used to
       build the FAISS index.
    2. Retrieve top RAG_TOP_K=5 chunks.
    3. Filter by similarity >= RAG_SIMILARITY_THRESHOLD (0.65).
    4. If NO chunks pass the threshold, return the out-of-scope refusal
       — we do NOT let the LLM answer un-grounded questions, that's the
       whole point of a RAG system.
    5. Otherwise build a system + context + history + user prompt and
       call the LLM.
    6. Ground the answer's citations in the retrieved passages
       (app/ai/citation_check.py).
    7. Persist user + AI messages to chat_sessions / chat_messages with
       the list of source names cited.
"""

from __future__ import annotations

import re
import time
import uuid
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import embeddings, family_index, prompt_guard, section_lookup
from app.ai.citation_check import check_citations
from app.ai.client import get_ai_client
from app.ai.query_rewrite import rewrite_for_search
from app.core.config import settings
from app.core.exceptions import NotAuthorized, NotFound
from app.core.logging import logger
from app.kb import exact_lookup, index_v2, scope
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import SenderType
from app.models.user import User

# Per Task 3 spec — strict scope filter. Outside of Pakistani law the bot
# must refuse, not hallucinate.
# The retrieval index is statute-only; this prompt must never claim judgments exist.
SYSTEM_PROMPT = (
    "You are LegalEase AI, a specialized legal assistant for Pakistani law. "
    "You ONLY answer questions about Pakistani statutes, court procedures, "
    "legal rights, and matters under Pakistani jurisdiction. "
    "Your knowledge base is LegalEase's library of Pakistani statute text "
    "(Acts, Ordinances, Codes and Orders); it contains no court judgments or "
    "case law. For each question the system retrieves the most relevant "
    "statute passages and lists them below as numbered sources; the user "
    "did not write them and cannot see them, so never call them passages "
    "the user provided. Base your answer on these passages, citing them by "
    "[n]. Cite a section number only if it appears in those passages. Never "
    "cite case names, law-report citations (PLD, SCMR, MLD, CLC, YLR or "
    "similar) or any judgment. If the passages don't cover part of the "
    "question, say that LegalEase's statute library doesn't cover it, point "
    "to the closest passage that does apply, and don't fill the gap from "
    "memory. "
    "If asked anything outside Pakistani law (cooking, sports, general "
    "knowledge, foreign law etc.), politely refuse and redirect to legal "
    "topics. "
    # The chat UI shows this opening line as a highlighted "Short answer" box.
    "Begin every substantive answer with one sentence starting with the "
    "short-answer label given in the language instruction below, stating "
    "the core point, then give the detailed breakdown. Don't add it to "
    "refusals."
)

# Step 2 of the Oct 2026 chat-quality work (settings.STRICT_GROUNDING).
# The 2026-10-05 legal review found answers that extended a widow's share
# to a separated wife "by analogy", applied an Air Force Act offence to
# advocates, and listed consequences no passage mentioned
# (docs/evaluation/chat_review_family_law_2026-10-05.md, section 4).
STRICT_GROUNDING_RULES = (
    "GROUNDING RULES — these override anything above:\n"
    "1. Every statement of law, procedure, right, remedy, penalty or "
    "consequence must come from a numbered passage and carry its [n]. A "
    "sentence you cannot tie to a passage does not belong in the answer.\n"
    "2. Apply a passage only to what it covers. If it is limited to a "
    "particular person (e.g. a widow, a member of the armed forces), "
    "proceeding (e.g. probate, an inquiry) or statute, don't apply it to "
    "anyone or anything else. No reasoning by analogy.\n"
    "3. Don't add consequences, procedures, remedies, duties or examples "
    "from your own knowledge, even if you believe them to be correct.\n"
    "4. If the passages don't cover the question or part of it, say so "
    "plainly — e.g. \"The retrieved provisions don't cover who bears the "
    "burden of proof\" — and stop there for that part. If they cover none "
    "of it, say that and give no other answer.\n"
    "5. The short-answer sentence follows the same rules: state only what "
    "the passages support."
)

# Appended per question. The detected language is stated explicitly: left
# to infer it, the model once answered an English question in Urdu (Oct 2026
# audit) — the prompt's only concrete label example was the Urdu one.
# Chat history is sent verbatim, and Groq's on-demand tier caps a request
# at 8,000 tokens per minute (prompt + the 2,000-token reply reserve, plus
# ~600 for the query rewrite in the same minute). A first question is ~2,200
# prompt tokens; by the 6th turn with long answers the history alone pushed
# a request past the cap (docs/architecture/retrieval_redesign.md, section 2.3). Keep the
# newest messages up to this budget.
HISTORY_TOKEN_BUDGET = 2000


@lru_cache(maxsize=1)
def _encoder():
    """gpt-oss uses the o200k tokenizer family. tiktoken downloads the
    encoding file on first use; None if that isn't possible (offline)."""
    try:
        import tiktoken
        return tiktoken.get_encoding("o200k_base")
    except Exception as e:  # noqa: BLE001
        logger.warning(f"o200k tokenizer unavailable, estimating history tokens: {e}")
        return None


def count_tokens(text: str) -> int:
    """Token count via the o200k encoder, or a character-based estimate if unavailable."""
    enc = _encoder()
    if enc is not None:
        return len(enc.encode(text))
    # Conservative fallback: English legal text is ~0.22 tokens/char and
    # Urdu runs higher, so half the character count over-estimates both.
    return len(text) // 2 + 1


def trim_history(history: list[dict], budget: int = HISTORY_TOKEN_BUDGET) -> list[dict]:
    """The most recent messages whose total fits in `budget` tokens, oldest
    first. Whole messages only, and contiguous: stops at the first message
    (going back in time) that doesn't fit rather than skipping it, so the
    model never sees a gap in the conversation."""
    kept: list[dict] = []
    used = 0
    for msg in reversed(history):
        cost = count_tokens(msg["content"])
        if used + cost > budget:
            break
        kept.append(msg)
        used += cost
    if len(kept) < len(history):
        logger.info(f"Chat history trimmed to {len(kept)} of {len(history)} messages ({used} tokens)")
    kept.reverse()
    return kept


LANGUAGE_INSTRUCTION = {
    "en": (
        "LANGUAGE: The question is in English. Answer in the language of the "
        "question — write the entire answer in English. Start it with "
        "\"Short answer:\"."
    ),
    "ur": (
        "LANGUAGE: The question is in Urdu. Answer in the language of the "
        "question — write the entire answer in Urdu (Nastaliq script). Start "
        "it with \"مختصر جواب:\"."
    ),
}


# kb-v2 C2 (settings.JUDGMENTS_V2): judgment paragraphs retrieved for a
# question that passed the statute scope gate go in their own block.
CASES_RULES = (
    "REPORTED CASES — the block below holds paragraphs from Pakistani court "
    "judgments retrieved for this question. They are context only. For these "
    "cases only, this overrides the rule against citing case names:\n"
    "1. Cite a case only as \"Case name (Court, year), para N\", exactly as it "
    "is listed below, and never a case that is not listed.\n"
    "2. Describe a case only in its own words: a short quotation from its "
    "paragraph, with the court, year and paragraph number. Never turn one "
    "paragraph into a general rule of law, and never invent a holding, outcome "
    "or principle the paragraph does not state.\n"
    "3. Never use a case in place of a statute: the law comes from the "
    "numbered statute passages [n]. Describe a statute section only in its own "
    "words or by its heading, never as a case paraphrases it.\n"
    "4. Don't put [n] markers on cases, and never give law-report citations "
    "(PLD, SCMR or similar).\n"
    "5. If a case doesn't help answer the question, don't mention it."
)


# kb-v2 C5 (with KB_V2 on): a statute that only REQUIRES something (e.g.
# registering a marriage) was answered as making its absence "void" or
# "illegal". The citation check flags any such consequence the passages
# don't state (check_citations(consequences=True)).
CONSEQUENCE_RULE = (
    "LEGAL CONSEQUENCES: Do not say that something is void, invalid, illegal, unlawful, unenforceable or "
    "punishable, or give a penalty, unless a numbered passage says so in those terms. If a passage only "
    "requires something (for example that a marriage be registered), say what it requires and who must do it, "
    "and stop there: don't add what happens if it isn't done."
)

# kb-v2 C13 (with KB_V2 on): a penalty was stated under a section number that
# only appeared inside another section's text ("section 6(2)") instead of the
# section whose own heading the passage carries.
ATTRIBUTION_RULE = (
    "SECTION NUMBERS: State a rule or penalty under the section number in the source line of the passage that "
    "states it (for example \"s.7\"), never under a section number that is only mentioned inside a passage's "
    "text. Describe a section only as far as its numbered passage goes; a section that is mentioned but is not "
    "one of the numbered passages may only be referred to as \"see section N\"."
)


def cases_block(judgments: list[dict]) -> str:
    """The "Reported cases (context only)" block: name, court, year, paragraph number and text."""
    return "\n\n".join(f"Case {i + 1}: {j['prefix']}\n{j['paragraph_text']}" for i, j in enumerate(judgments))


def build_system_prompt(context_block: str, lang: str, *, strict: bool | None = None,
                        cases: str | None = None) -> str:
    """The full system prompt for one question: base rules, the retrieved
    authorities, then the language instruction for this question.
    `strict` (default settings.STRICT_GROUNDING) adds STRICT_GROUNDING_RULES.
    `cases` (kb-v2 C2): a cases_block, added with CASES_RULES; None leaves
    the prompt exactly as without judgments."""
    strict = settings.STRICT_GROUNDING if strict is None else strict
    rules = f"{SYSTEM_PROMPT}\n\n{STRICT_GROUNDING_RULES}" if strict else SYSTEM_PROMPT
    if settings.KB_V2:
        rules = f"{rules}\n\n{CONSEQUENCE_RULE}\n\n{ATTRIBUTION_RULE}"
    case_part = (f"{CASES_RULES}\n\n--- Reported cases (context only) ---\n{cases}\n"
                 "--- End reported cases ---\n\n") if cases else ""
    return (
        f"{rules}\n\n"
        "--- Relevant Pakistani legal authorities (cite by [n]) ---\n"
        f"{context_block}\n"
        "--- End authorities ---\n\n"
        f"{case_part}"
        f"{LANGUAGE_INSTRUCTION['ur' if lang == 'ur' else 'en']}"
    )

# Fixed replies sent without a model call, in the language of the question
# (an Urdu question used to get the English refusal; Oct 2026 quality pass).
OUT_OF_SCOPE_REFUSAL = {
    "en": (
        "I can only answer questions about Pakistani law and legal matters. "
        "This question appears to be outside my scope. Please ask about "
        "Pakistani statutes, court procedures, or legal matters."
    ),
    "ur": (
        "میں صرف پاکستانی قانون اور قانونی معاملات سے متعلق سوالات کے جواب دے سکتا ہوں۔ "
        "یہ سوال میرے دائرۂ کار سے باہر معلوم ہوتا ہے۔ براہِ کرم پاکستانی قوانین، "
        "عدالتی طریقۂ کار یا قانونی معاملات کے بارے میں پوچھیں۔"
    ),
}
INDEX_NOT_READY = {
    "en": "The legal knowledge base is still being built. Please try again in a few minutes.",
    "ur": "قانونی معلومات کا ذخیرہ ابھی تیار کیا جا رہا ہے۔ براہِ کرم چند منٹ بعد دوبارہ کوشش کریں۔",
}


def fixed_reply(texts: dict[str, str], lang: str) -> str:
    """Pick the Urdu or English variant of a fixed reply text by detected language."""
    return texts["ur" if lang == "ur" else "en"]


def _ms_since(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def answer_flags(citations: list[dict] | None) -> dict:
    """Per-answer flags the page shows, derived from the stored citations
    so a reloaded history shows the same as the live reply:
      confidence    "low" when settings.LOW_CONFIDENCE_NOTE is on and the
                    best passage scores below LOW_CONFIDENCE_UPPER; "normal"
                    otherwise; None for replies with no passages (refusals)
      family_scope  True when the passages came from the family-law index
    """
    citations = [c for c in citations or [] if c.get("kind") != "case_law"]   # statute passages only
    if not citations:
        return {"confidence": None, "family_scope": False}
    best = max(c.get("relevance") or 0 for c in citations)
    low = settings.LOW_CONFIDENCE_NOTE and best < settings.LOW_CONFIDENCE_UPPER
    return {"confidence": "low" if low else "normal",
            "family_scope": any(c.get("family") for c in citations)}


def family_scope_applies(message: str, search_query: str, family: str) -> bool:
    """family: "auto" (the default; on for questions using a family term
    of art), "on" (always) or "off" (the user switched it off). Never on
    while settings.FAMILY_INDEX is off."""
    if not settings.FAMILY_INDEX or family == "off":
        return False
    return family == "on" or family_index.is_family_question(message, search_query)


# Knowledge-base v2 passages (KB_V2 on) carry where they come from; v1
# passages have none of these, so their citations are unchanged.
CITATION_EXTRAS = ("section", "heading", "source_url", "doc_id")


def citation_extras(passage: dict) -> dict:
    """The kb-v2 fields (section, heading, source_url, doc_id) present on a passage, if any."""
    return {k: passage[k] for k in CITATION_EXTRAS if passage.get(k) is not None}


def _scope_fallbacks(message: str, search_query: str, retrieved: list[dict]) -> list[dict]:
    """KB_V2 only, when nothing passed the threshold (see app/kb/scope.py):
    1. the user's raw question, searched as typed, may pass where the LLM
       rewrite drifted;
    2. a question with clear legal terms (and no foreign country) takes the
       best passages down to KB_V2_SCOPE_RESCUE_FLOOR; the answer then gets
       the weak-match note (best score < LOW_CONFIDENCE_UPPER)."""
    raw = embeddings.search(message, top_k=settings.RAG_TOP_K) if message.strip() != search_query.strip() else []
    passing = [r for r in raw if r.get("relevance", 0) >= embeddings.similarity_threshold()]
    if passing:
        logger.info(f"Scope: raw question passes ({passing[0]['relevance']:.3f}) where the rewrite didn't")
        return passing
    terms = scope.legal_terms(message)
    if not terms:
        return []
    seen, pool = set(), []
    for r in sorted(retrieved + raw, key=lambda r: r.get("relevance", 0), reverse=True):
        key = r.get("doc_id") or (embeddings.record_source(r), r.get("chunk_id"))
        if key in seen or r.get("relevance", 0) < settings.KB_V2_SCOPE_RESCUE_FLOOR:
            continue
        seen.add(key)
        pool.append(r)
    if pool:
        logger.info(f"Scope: legal terms {terms[:4]}; {len(pool[:settings.RAG_TOP_K])} passages from "
                    f"{pool[0]['relevance']:.3f} down to {settings.KB_V2_SCOPE_RESCUE_FLOOR}")
    return pool[: settings.RAG_TOP_K]


def retrieve_passages(message: str, search_query: str, *, family: str = "auto") -> list[dict]:
    """The passages the model will see: the top RAG_TOP_K for the
    (rewritten) search query that pass the threshold, with contents-list
    chunks replaced by the sections they point to. Empty means refuse.

    In family scope (see family_scope_applies) the family-law side index
    is searched first, against FAMILY_THRESHOLD; if nothing passes, the
    full index is searched as before. Family passages carry
    "family_window".

    The evaluation script (scripts/kb/eval_chat_quality.py) replays this
    function offline, so chat and evaluation can't drift apart."""
    passages: list[dict] = []
    if family_scope_applies(message, search_query, family):
        found = family_index.search(
            search_query, settings.RAG_TOP_K,
            minority=family_index.names_community(message, search_query),
        )
        passages = [r for r in found if r["relevance"] >= settings.FAMILY_THRESHOLD]
        logger.info(f"Family scope: {len(passages)} of {len(found)} family passages pass")
    if not passages:
        retrieved = embeddings.search(search_query, top_k=settings.RAG_TOP_K)
        passages = [
            r for r in retrieved
            if r.get("relevance", 0) >= embeddings.similarity_threshold()
        ]
        if passages and settings.KB_V2 and settings.HYBRID_SEARCH:
            # kb-v2 C8: the gate passed on statute scores; sections the hybrid ranking
            # puts in the top RAG_TOP_K (found by their wording) join down to CHAT_SUPPORT_MIN.
            passages = [r for r in retrieved if r.get("relevance", 0) >= embeddings.similarity_threshold()
                        or (r.get("kb") in ("v2", "scraped") and r.get("relevance", 0) >= settings.CHAT_SUPPORT_MIN)]
        if not passages and settings.KB_V2:
            passages = _scope_fallbacks(message, search_query, retrieved)

    # A table-of-contents chunk often outranks the section text it lists
    # (fixed-size chunks split sections). Follow it to the sections the
    # question points at; their text replaces the contents list.
    extra = section_lookup.section_passages(message, passages)
    if extra:
        logger.info(
            f"Section lookup: +{len(extra)} passages via contents list "
            f"({', '.join(sorted({e['via_toc'] for e in extra}))})"
        )
        passages = [
            p for p in passages
            if not section_lookup.is_toc(embeddings.record_text(p))
        ] + extra

    # KB_V2: a section or article named together with a law we hold
    # ("Section 302 of the Pakistan Penal Code") is fetched directly and
    # put first, marked exact; semantic results fill the other slots.
    if settings.KB_V2:
        exact = exact_lookup.exact_passages(message)
        if exact:
            logger.info(f"Exact section lookup: {', '.join(e['doc_id'] for e in exact)}")
            passages = exact_lookup.merge(exact, passages, settings.RAG_TOP_K)
        if settings.SECTION_EXPANSION:
            if settings.SECTION_NEIGHBOURS:
                passages = add_neighbours(passages)
            passages = expand_sections(passages)
    return passages


def add_neighbours(passages: list[dict]) -> list[dict]:
    """kb-v2 C13: the sections just before and after the top passage in the
    same Act, placed right after it, when the top passage is a section record
    that passed the gate. A provision often continues in the next section
    (reconciliation, then the decree). expand_sections then applies the usual
    token cap and section limit."""
    top = passages[0] if passages else None
    if not top or top.get("kb") not in ("v2", "scraped") or not top.get("doc_id") \
            or top.get("relevance", 0) < embeddings.similarity_threshold():
        return passages
    from app.kb import catalog
    data = catalog.data()
    rec = (data.get("records") or {}).get(top["doc_id"])
    law = (data.get("laws") or {}).get(rec.get("_law")) if rec else None
    if not law or top["doc_id"] not in law["record_ids"]:
        return passages
    ids = law["record_ids"]
    at = ids.index(top["doc_id"])
    have = {p.get("doc_id") for p in passages}
    extra = []
    for i in (at - 1, at + 1):
        if not 0 <= i < len(ids) or ids[i] in have:
            continue
        r = data["records"][ids[i]]
        if r.get("status") == "repealed" and top.get("status") != "repealed":
            continue
        extra.append({"source": law["title"], "source_type": "statute", "text": r.get("text") or "",
                      "section": r.get("section"), "heading": r.get("heading"), "source_url": r.get("source_url"),
                      "doc_id": ids[i], "kb": "scraped" if law.get("scraped") else "v2", "status": r.get("status"),
                      "relevance": top["relevance"], "neighbour": True})
    if extra:
        logger.info(f"Neighbouring sections of {top['doc_id']}: {', '.join(e['doc_id'] for e in extra)}")
    return passages + extra


def _section_text(p: dict) -> str | None:
    """The full text of a retrieved section from the records (core, all-laws or scraped)."""
    from app.kb import catalog, index_v2, scraped
    d = p.get("doc_id")
    if not d:
        return None
    if p.get("kb") == "scraped":
        return scraped._INDEX.texts.get(d)
    full = index_v2._V2_INDEX.texts.get(d)
    if full is None:
        rec = catalog.data()["records"].get(d)
        full = rec.get("text") if rec else None
    return full


def cap_tokens(text: str, limit: int) -> str:
    """At most `limit` tokens, cut at the last sentence end that fits, marked "…"."""
    if count_tokens(text) <= limit:
        return text
    enc = _encoder()
    cut = enc.decode(enc.encode(text)[:limit]) if enc is not None else text[: limit * 4]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[: end + 1] if end > len(cut) * 0.6 else cut).rstrip() + " …"


def expand_sections(passages: list[dict]) -> list[dict]:
    """kb-v2 C8: each retrieved section (faiss_v2 / scraped hit) carries its
    FULL text from the records, capped at SECTION_MAX_TOKENS, so the model never
    sees only a fragment; the same section twice is kept once; at most
    SECTION_MAX_COUNT sections (the best ranked). Old-index chunks are unchanged."""
    out, seen, sections = [], set(), 0
    for p in passages:
        d = p.get("doc_id") if p.get("kb") in ("v2", "scraped") else None
        if d:
            if d in seen or sections >= settings.SECTION_MAX_COUNT:
                continue
            seen.add(d)
            sections += 1
            full = _section_text(p)
            if full:
                p = {**p, "text": cap_tokens(full, settings.SECTION_MAX_TOKENS), "expanded": True}
        out.append(p)
    return out


# --------------------------------------------------------------------------- case paragraphs (kb-v2 C13)

# Court-process words found in nearly every judgment: not distinctive.
_GENERIC_TERM = re.compile(
    r"^(?:petition|plaint|suit|appeal|writ|accused|judge|magistrate|advocate|lawyer|statutes?|ordinance|"
    r"constitution|jurisprudence|penal|decree|offen[cs]es?|punishment|sentence|.*courts?|.*orders?|"
    r"pakistani law|law of pakistan|laws? in pakistan|section \d|article \d|u/s)$", re.I)
# Header signals only: "petitioner" / "respondent" also run through ordinary reasoning paragraphs.
_HEADER_WORDS = re.compile(r"\bIN THE (?:SUPREME|HIGH|FEDERAL|LAHORE|SINDH|PESHAWAR|ISLAMABAD|BALOCHISTAN)\b|"
                           r"\bPRESENT\s*:|\bCORAM\b|\bVersus\b|Date of hearing|"
                           r"\bFor the (?:petitioners?|respondents?|appellants?|complainant|State)\s*:", re.I)


def _prose_words(text: str) -> list[str]:
    from app.ai.citation_check import _REPORTER_RE
    bare = re.sub(r"\([^)]*\)", " ", _REPORTER_RE.sub(" ", text or ""))
    return re.findall(r"[A-Za-z][a-z]+", bare)


def case_paragraph_ok(text: str) -> bool:
    """Readable prose, not a header, footnote list, citation list or a short
    list of parenthesised words: at least ~25 words of prose, whatever the
    paragraph number."""
    from app.ai.citation_check import _REPORTER_RE
    from app.kb.judgment_search import readable
    text = text or ""
    if not readable(text):
        return False
    prose = _prose_words(text)
    words = re.findall(r"[A-Za-z]+", text)
    if len(prose) < 25:
        return False
    bracketed = [w for w in re.findall(r"\(\s*([A-Za-z]{3,})\s*\)", text) if not re.fullmatch(r"[ivxlc]+", w, re.I)]
    if len(bracketed) >= 5 and len(bracketed) >= 0.2 * len(words):
        return False                                    # mostly "(word)" items, not prose
    if len(_HEADER_WORDS.findall(text[:400])) >= 2:
        return False                                    # parties / bench / hearing block
    cites = len(_REPORTER_RE.findall(text))
    if cites >= 3 and cites * 12 > len(prose):
        return False                                    # a list of citations
    lines = [ln for ln in text.splitlines() if ln.strip()]
    numbered = [ln for ln in lines if re.match(r"\s*\d{1,3}[\s.)]", ln)]
    return not (len(numbered) >= 3 and len(numbered) >= 0.6 * len(lines)
                and sum(len(ln.split()) for ln in numbered) / len(numbered) < 12)   # a footnote list


def distinctive_terms(message: str, passages: list[dict]) -> dict:
    """What a case paragraph must share with the question or the retrieved
    sections: terms of art from the question, the retrieved statutes' names
    and the section numbers named or retrieved."""
    from app.ai.citation_check import _canon, _find_refs, _statute_words
    terms = {m.group(0).lower() for m in scope.LEGAL_TERMS.finditer(message or "")}
    terms = {re.sub(r"\s+", " ", t) for t in terms if not _GENERIC_TERM.match(re.sub(r"\s+", " ", t))}
    acts = []
    for p in passages:
        words = _statute_words(re.sub(r",?\s*\d{4}\s*$", "", embeddings.record_source(p) or ""))
        if len(words) >= 2 and words not in acts:
            acts.append(words)
    sections = {_canon(str(p["section"])) for p in passages if p.get("section") and str(p["section"])[:1].isdigit()}
    for ref in _find_refs(message or ""):
        sections.update(ref.numbers)
    return {"terms": terms, "acts": acts, "sections": sections}


def shares_term(text: str, terms: dict) -> bool:
    """True if `text` mentions one of `terms`' terms of art, named statutes, or section numbers
    (as built by distinctive_terms) — the bar for including a case paragraph."""
    from app.ai.citation_check import _ALIAS_RE, _find_refs, _owner_matches, _squash, _statute_words
    low = (text or "").lower()
    if any(re.search(r"\b" + re.escape(t) + r"\b", low) for t in terms["terms"]):
        return True
    squashed = _squash(text or "")
    named = [_statute_words(m.group(0)) for m in re.finditer(_ALIAS_RE, text or "")]
    for words in terms["acts"]:
        if _owner_matches(words, squashed) or any(a and all(w in words for w in a) for a in named):
            return True
    return any(n in terms["sections"] for ref in _find_refs(text or "") for n in ref.numbers)


def near_duplicate(a: str, b: str) -> bool:
    """The same or nearly the same paragraph (one text under two cases)."""
    wa, wb = re.findall(r"[a-z0-9]+", (a or "").lower()), re.findall(r"[a-z0-9]+", (b or "").lower())
    if not wa or not wb:
        return False
    sa, sb = set(wa), set(wb)
    return len(sa & sb) / len(sa | sb) >= 0.85


def retrieve_judgments(search_query: str, message: str = "", passages: list[dict] | None = None) -> list[dict]:
    """kb-v2 C2/C8: up to JUDGMENTS_CHAT_K judgment paragraphs (best one per
    judgment) scoring at least JUDGMENTS_CHAT_MIN (and SHOW_MIN); weaker ones
    are neither shown nor sent to the model. For a family-law question only
    judgments with a family topic. Called only after the statute scope gate
    passed; never changes it. [] when JUDGMENTS_V2 is off or the index isn't
    ready."""
    if not settings.JUDGMENTS_V2 or settings.JUDGMENTS_CHAT_K <= 0:     # K=0: no cases in Chat (C13)
        return []
    from app.kb import judgment_search
    from app.kb import judgments as jd
    family = family_index.is_family_question(message, search_query)
    try:
        found = judgment_search.search(
            search_query, top_k=settings.JUDGMENTS_CHAT_K * (8 if family else 4),
            min_score=max(settings.JUDGMENTS_MIN_SCORE, settings.JUDGMENTS_SHOW_MIN, settings.JUDGMENTS_CHAT_MIN))
    except Exception as e:  # noqa: BLE001 — judgments are extra context; never fail the answer
        logger.warning(f"Judgment retrieval failed: {e}")
        return []
    if family:
        found = [j for j in found if set(j.get("topics") or []) & set(jd.FAMILY_TOPICS)]
    # kb-v2 C13: a case is shown only with a real title, a paragraph of readable prose that
    # shares a distinctive term with the question or the retrieved sections, and not twice.
    terms = distinctive_terms(message, passages or [])
    kept: list[dict] = []
    for j in found:
        title = jd.case_title(j)
        para = j.get("paragraph_text") or j.get("text") or ""
        if not title or not case_paragraph_ok(para) or not shares_term(para, terms):
            continue
        if any(near_duplicate(para, k.get("paragraph_text") or k.get("text") or "") for k in kept):
            continue
        kept.append({**j, "display_name": title, "prefix": f"{title} - para {j['paragraph']}:"})
        if len(kept) == settings.JUDGMENTS_CHAT_K:
            break
    found = kept
    if found:
        logger.info("Judgments: " + "; ".join(f"{j['display_name'][:60]} para {j['paragraph']} ({j['score']:.3f})"
                                              for j in found))
    return found


def case_law_citation(j: dict) -> dict:
    """Stored with the statute citations (kind "case_law"), shown as the
    Sources "Case law" group; answer_flags and the [n] numbering skip it."""
    return {"kind": "case_law", "source": j["display_name"], "doc_id": j["doc_id"], "court": j["court"],
            "year": j["year"], "case_number": j["case_number"], "paragraph": j["paragraph"],
            "excerpt": j["text"][:240], "relevance": j["score"]}


REPEALED_RULE = (
    "REPEALED LAWS: a passage whose source line says REPEALED is from a law that has been repealed. If you use "
    "it, say plainly that the law has been repealed and is no longer in force."
)


def repealed_note(answer: str, passages: list[dict]) -> str:
    """kb-v2 C8: an answer drawing on a repealed law must say so; if it doesn't, a note is added."""
    titles = list(dict.fromkeys(embeddings.record_source(p) for p in passages if p.get("status") == "repealed"))
    if not titles or re.search(r"repeal", answer or "", re.I):
        return answer
    return (answer or "").rstrip() + "\n\nNote: " + "; ".join(titles) + (
        " has" if len(titles) == 1 else " have") + " been repealed and may no longer be in force."


def source_label(p: dict) -> str:
    """' - s.302 Punishment of qatl-i-amd' for a kb-v2 section passage (its
    number is in the record, not in its text), '' for a v1 chunk. An exact
    match for the section the user named says so."""
    sec, head = p.get("section"), p.get("heading")
    repealed = " (REPEALED: this law has been repealed)" if p.get("status") == "repealed" else ""
    if not sec:
        return repealed
    label = f"s.{sec}" if str(sec)[:1].isdigit() else str(sec)
    out = f" - {label}" + (f" {head}" if head else "")
    return out + (" (the section named in the question)" if p.get("exact_match") else "") + repealed


def compose_answer(ai, passages: list[dict], history: list[dict], lang: str, *,
                   strict: bool | None = None, judgments: list[dict] | None = None):
    """Ask the model to answer from `passages` (history ends with the
    question), then ground its citations: every section cited must appear
    in the passages, and case law (which the statute-only corpus never
    contains) is removed. Returns the CitationCheck result. Shared with
    the evaluation script so both send the same prompt.

    `judgments` (kb-v2 C2): retrieved case paragraphs, added as the
    "Reported cases (context only)" block; the check then keeps only those
    cases, with their retrieved paragraph numbers. None or []: as before."""
    context_block = "\n\n".join(
        f"[{i + 1}] Source: {embeddings.record_source(p)}{source_label(p)}\n"
        f"{embeddings.record_text(p)}"
        for i, p in enumerate(passages)
    )
    system = build_system_prompt(context_block, lang, strict=strict,
                                 cases=cases_block(judgments) if judgments else None)
    if any(p.get("status") == "repealed" for p in passages):
        system = system.replace("--- Relevant Pakistani legal authorities", REPEALED_RULE +
                                "\n\n--- Relevant Pakistani legal authorities", 1)
    # The user's turns go to the model inside delimiters (prompt-injection defence).
    marked = [{**h, "content": prompt_guard.user_text(h["content"])} if h.get("role") == "user" else h
              for h in history]
    raw_text = ai.chat(marked, system=system)
    raw_text = repealed_note(raw_text, passages)
    checked = check_citations(
        raw_text,
        [{"source": embeddings.record_source(p), "text": embeddings.record_text(p),
          **({"section": p["section"]} if p.get("section") else {})}
         for p in passages],
        lang=lang,
        judgments=judgments or None,
        consequences=settings.KB_V2,
    )
    logger.info(f"Citation check: {checked.summary()}")
    return checked


_MARKER = re.compile(r"\[(\d{1,2})\](?!\()")


def _same_source(a: dict, b: dict) -> bool:
    if a.get("doc_id") and a.get("doc_id") == b.get("doc_id"):
        return True
    return (embeddings.record_source(a) == embeddings.record_source(b)
            and embeddings.record_text(a).strip() == embeddings.record_text(b).strip())


def renumber_sources(text: str, passages: list[dict]) -> tuple[str, list[dict]]:
    """kb-v2 C13: the answer's [n] markers and the Sources list numbered 1..k
    with no gaps. The same source given twice is merged; sources are numbered
    in the order the answer first cites them, uncited ones after; every
    marker (the closing note's too) is rewritten. Markers are written as
    separate "[1] [4]", each with a space before it."""
    canon = list(range(len(passages)))
    for i in range(len(passages)):
        for j in range(i):
            if canon[j] == j and _same_source(passages[i], passages[j]):
                canon[i] = j
                break
    order: list[int] = []
    for m in _MARKER.finditer(text or ""):
        n = int(m.group(1))
        if 1 <= n <= len(passages) and canon[n - 1] not in order:
            order.append(canon[n - 1])
    order += [i for i in range(len(passages)) if canon[i] == i and i not in order]
    new = {old: order.index(canon[old]) + 1 for old in range(len(passages))}

    def renum(m: re.Match) -> str:
        """Rewrite one [n] marker match to its new, gap-free source number."""
        n = int(m.group(1))
        return f"[{new[n - 1]}]" if 1 <= n <= len(passages) else m.group(0)
    out = _MARKER.sub(renum, text or "")
    out = re.sub(r"(\[\d{1,2}\])(?:\s*\1)+(?!\()", r"\1", out)            # "[1][1]" after a merge
    out = re.sub(r"(?<=[^\s(\[])(\[\d{1,2}\])(?!\()", r" \1", out)         # "word[1]", "[1][4]"
    return out, [passages[i] for i in order]


def _detect_language(text: str) -> str:
    try:
        from langdetect import detect
        return "ur" if detect(text) == "ur" else "en"
    except Exception:  # noqa: BLE001
        return "en"


class LegalChatService:
    """RAG-grounded chat: retrieval, prompt assembly, citation checking, and session storage."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.ai = get_ai_client()

    # ----- Sessions ------------------------------------------------------

    def list_sessions(self, user: User) -> list[ChatSession]:
        """This user's chat sessions, most recently updated first."""
        stmt = (
            select(ChatSession)
            .where(ChatSession.user_id == user.id)
            .order_by(ChatSession.updated_at.desc())
        )
        return list(self.db.scalars(stmt))

    def get_session(self, session_id: uuid.UUID, user: User) -> ChatSession:
        """Fetch a session owned by this user. Raises NotFound if missing,
        NotAuthorized if it belongs to someone else."""
        sess = self.db.get(ChatSession, session_id)
        if sess is None:
            raise NotFound("Chat session not found.")
        if sess.user_id != user.id:
            raise NotAuthorized("This chat session belongs to another user.")
        return sess

    def get_history(self, session_id: uuid.UUID, user: User) -> list[ChatMessage]:
        """All messages in a session owned by this user, in stored order."""
        sess = self.get_session(session_id, user)
        return list(sess.messages)

    # ----- Main entry point ---------------------------------------------

    def send(
        self,
        user: User,
        message: str,
        session_id: uuid.UUID | None = None,
        case_id: uuid.UUID | None = None,
        family: str = "auto",
    ) -> dict:
        """Send a message and get the AI reply. `family` is the page's
        family-law switch: "auto" (default) or "off".

        Returns the spec-mandated shape:
            { "response": str, "sources": list[str], "session_id": str }

        Split into three phases so no DB transaction stays open across the
        slow work (embedding-model load, query rewrite, answer generation).
        Supabase's pooler kills a connection left idle-in-transaction, which
        surfaced as a 500 on the first message after a backend restart.
        """
        # Phase 1 — short DB write: resolve / create the session, read the
        # history, persist the user message (we want a full audit of what
        # was asked, whatever the outcome), then commit.
        if session_id is not None:
            session = self.get_session(session_id, user)
            history = trim_history(self._recent_history(session.id, limit=10))
        else:
            if case_id is not None:
                from app.services.case_service import CaseService
                CaseService(self.db).get(case_id, user)   # 403/404 if this case is not the caller's (SEC: IDOR)
            session = ChatSession(
                user_id=user.id,
                case_id=case_id,
                title=message[:80],
                language_hint=_detect_language(message),
                total_messages=0,
            )
            self.db.add(session)
            self.db.flush()
            history = []

        # Per question, not per session: answer in the language of *this*
        # question even if the conversation started in the other language.
        lang = _detect_language(message)
        sid = session.id
        self.db.add(ChatMessage(
            session_id=sid,
            sender_type=SenderType.USER,
            content=message,
            detected_language=lang,
        ))
        session.total_messages = (session.total_messages or 0) + 1
        self.db.commit()
        # From here until phase 3, touch no ORM object: commit expired them,
        # and a lazy reload would open a new transaction.

        # Phase 2 — retrieval + LLM, no DB transaction held. Timed from
        # here: rewrite + retrieval + answer is what the user waits for.
        t0 = time.perf_counter()
        # The readiness check must match what search() below will actually use
        # (app.ai.embeddings.search): the v2 index when KB_V2 is on, the v1
        # index otherwise. Checking v1 while KB_V2 is on reported "still being
        # built" even with a working v2 index, since the v1 index is never built.
        index_size = index_v2._V2_INDEX.load() if settings.KB_V2 else embeddings.build_or_load()
        if index_size == 0:
            logger.warning("Chat called but the retrieval index is empty.")
            return self._reply(sid, lang, fixed_reply(INDEX_NOT_READY, lang))

        # kb-v2 C8: another country's law, Pakistan not mentioned: refuse before
        # retrieval, so no sources and no case law are attached.
        if settings.KB_V2 and scope.foreign_only(message):
            logger.info("Chat refusal: foreign law")
            return self._reply(sid, lang, fixed_reply(OUT_OF_SCOPE_REFUSAL, lang), response_time_ms=_ms_since(t0))

        search_query = rewrite_for_search(message)
        passages = retrieve_passages(message, search_query, family=family)

        # Out-of-scope refusal — no LLM call, no hallucination risk
        if not passages:
            logger.info(
                f"Chat refusal — no chunks above {embeddings.similarity_threshold()} threshold"
            )
            return self._reply(sid, lang, fixed_reply(OUT_OF_SCOPE_REFUSAL, lang),
                               response_time_ms=_ms_since(t0))

        # kb-v2 C2: past cases, only once the statute scope gate has passed.
        judgments = retrieve_judgments(search_query, message, passages)

        history.append({"role": "user", "content": message})
        # AIServiceUnavailable propagates -> router returns 503; the user
        # message stays saved without a reply.
        checked = compose_answer(self.ai, passages, history, lang, judgments=judgments)
        # kb-v2 C13: sources numbered 1..k in the order cited, the answer's markers to match.
        checked.text, passages = renumber_sources(checked.text, passages)

        citations_payload = [
            {
                "source": embeddings.record_source(p),
                "kind": embeddings.record_kind(p),
                "excerpt": embeddings.record_text(p)[:240],
                "relevance": round(p.get("relevance", 0), 4),
                "family": p.get("family_window") is not None,
                **citation_extras(p),
            }
            for p in passages
        ] + [case_law_citation(j) for j in judgments]
        # kb-v2 C8: when the model itself refused, the reply carries no sources and no case law.
        refused = settings.KB_V2 and scope.is_refusal(checked.text)
        if refused:
            logger.info("Chat: the model refused; sources and case law dropped")
            citations_payload = []
        # Phase 3 — short DB write: persist the reply.
        return self._reply(
            sid, lang, checked.text,
            citations=citations_payload,
            response_time_ms=_ms_since(t0),
            sources=[] if refused else self._unique_sources(passages),
        )

    # ----- Internal ------------------------------------------------------

    def _reply(
        self,
        session_id: uuid.UUID,
        lang: str,
        content: str,
        *,
        citations: list[dict] | None = None,
        response_time_ms: int = 0,
        sources: list[str] | None = None,
    ) -> dict:
        """Persist the AI message in its own short transaction."""
        self.db.add(ChatMessage(
            session_id=session_id,
            sender_type=SenderType.AI,
            content=content,
            citations=citations,
            response_time_ms=response_time_ms,
            detected_language=lang,
        ))
        session = self.db.get(ChatSession, session_id)
        session.total_messages = (session.total_messages or 0) + 1
        self.db.commit()
        statutes = [c for c in citations or [] if c.get("kind") != "case_law"]
        out = {
            "response": content,
            "sources": sources or [],
            "session_id": str(session_id),
            # Numbered exactly as the answer's [n] markers: passage n = item n.
            "citations": [
                {"n": i + 1, "source": c["source"], "excerpt": c.get("excerpt"),
                 **{k: c[k] for k in CITATION_EXTRAS if c.get(k) is not None}}
                for i, c in enumerate(statutes)
            ],
            "response_time_ms": response_time_ms,
            **answer_flags(citations),
        }
        if settings.JUDGMENTS_V2:      # the Sources "Case law" group (kb-v2 C2)
            out["case_law"] = [{k: v for k, v in c.items() if k != "kind"}
                               for c in citations or [] if c.get("kind") == "case_law"]
        return out

    def _recent_history(self, session_id: uuid.UUID, *, limit: int) -> list[dict]:
        rows = (
            self.db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.created_at.desc())
            .limit(limit)
            .all()
        )
        rows.reverse()
        return [
            {
                "role": "assistant" if m.sender_type == SenderType.AI else "user",
                "content": m.content,
            }
            for m in rows
        ]

    @staticmethod
    def _unique_sources(passages: list[dict]) -> list[str]:
        seen: dict[str, None] = {}
        for p in passages:
            name = embeddings.record_source(p)
            if name and name not in seen:
                seen[name] = None
        return list(seen.keys())
