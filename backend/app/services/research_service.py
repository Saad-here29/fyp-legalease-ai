"""AI Legal Research service — semantic search over Pakistani legal corpus.

Backed by sentence-transformers embeddings + FAISS IndexFlatIP for cosine
similarity. The index is built by `ai-services/corpus_builder/build_corpus.py`
and persisted to disk; this service loads it on first request.

The metadata format is the corpus_builder format:
    { source, source_type, chunk_id, text }
Legacy seed format (`title`, `content`, ...) also still works via the
record_* helpers in app.ai.embeddings.
"""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.ai import embeddings, prompt_guard
from app.ai.client import get_ai_client
from app.ai.query_rewrite import rewrite_for_search
from app.core.config import settings
from app.schemas.research import JudgmentResult, ResearchResult, StructuredAnalysis

# Map raw corpus filenames → human-readable titles. Anything matching a
# known statute is renamed; other sources keep their title.
_STATUTE_TITLES: dict[str, str] = {
    "Pakistan_Penal_Code": "Pakistan Penal Code 1860",
    "Code_of_Criminal_Procedure_1898": "Code of Criminal Procedure 1898",
    "Family_Courts_Act_1964": "Family Courts Act 1964",
    "Muslim_Family_Laws_Ordinance_1961": "Muslim Family Laws Ordinance 1961",
    "Zainab_Alert_Act_2020": "Zainab Alert, Response and Recovery Act 2019",
    "Pakistani_Legal_Reference": "Pakistani Legal Reference",
}

def _friendly_title(source: str) -> str:
    """Convert the raw corpus source key into a presentable title."""
    if source in _STATUTE_TITLES:
        return _STATUTE_TITLES[source]
    # Fallback: replace underscores with spaces, title-case it
    return source.replace("_", " ").strip()


def _trim_to_sentence(text: str, *, max_len: int = 800) -> str:
    """Trim leading partial-word fragments so the excerpt starts at a clean
    sentence or capitalised word boundary. Chunks are sliding-window cuts,
    so they often start mid-sentence — that looks bad in the UI.

    If the text already starts cleanly (capital letter or Urdu char),
    we leave it alone so we don't drop the first sentence of a clean passage."""
    if not text:
        return ""
    s = text.lstrip()
    # Already starts cleanly? Don't touch it.
    if s and (s[0].isupper() or 0x600 <= ord(s[0]) <= 0x6FF):
        return s

    # Otherwise advance past the leading fragment to the next sentence start
    boundary = re.search(r"[.!?]\s+[A-Z؀-ۿ]", s)
    if boundary and boundary.start() < max_len // 2:
        s = s[boundary.start() + 1 :].lstrip()
    # Strip any remaining non-alpha prefix like ", a, where..."
    s = re.sub(r"^[^A-Z؀-ۿ]+", "", s, count=1)
    return s.strip() or text.strip()


def with_kb_metadata(hit: dict) -> dict:
    """A hit plus the knowledge-base metadata the Research filters use.
    v2 hits carry it; an old-index chunk gets category/year/tier from
    category_map.json when its source title matched a Pakistan Code listing,
    and nothing otherwise (it then drops out when a filter is active)."""
    from app.kb import catalog
    if "_kb_meta" in hit:
        return hit
    out = dict(hit)
    if hit.get("kb") in ("v2", "scraped"):          # scraped: kb-v2 C3
        out["kb_law_id"] = (hit.get("doc_id") or "").split("/")[1] if "/" in (hit.get("doc_id") or "") else None
        if not out.get("category"):           # a chunk built before the category override existed
            out["category"] = catalog.override_category(hit.get("source"))
        out["_kb_meta"] = True
    else:
        meta = catalog.v1_metadata(embeddings.record_source(hit))
        if meta:
            out.update({k: v for k, v in meta.items() if out.get(k) is None})
        out["_kb_meta"] = bool(meta)
    return out


def matches_kb_filters(hit: dict, f: dict) -> bool:
    """True if a with_kb_metadata-enriched hit satisfies every given category/
    jurisdiction/source_tier/year filter. False whenever the hit has no known kb metadata."""
    if not hit.get("_kb_meta"):
        return False
    if f.get("category") and (hit.get("category") or "").lower() != f["category"].lower():
        return False
    if f.get("jurisdiction") and (hit.get("jurisdiction") or "").lower() != f["jurisdiction"].lower():
        return False
    if f.get("source_tier") is not None and hit.get("source_tier") != f["source_tier"]:
        return False
    yr = hit.get("year")
    if f.get("year_from") is not None and (yr is None or yr < f["year_from"]):
        return False
    return not (f.get("year_to") is not None and (yr is None or yr > f["year_to"]))


def filter_coverage() -> dict:
    """Documents in the searchable library whose category and year are known."""
    from app.kb import catalog, index_v2
    embeddings.build_or_load()          # the old index must be loaded to count its documents
    v1 = {embeddings.record_source(m) for m in embeddings._META}
    excluded = set()
    if settings.KB_V2 and index_v2._V2_INDEX.load():
        excluded = index_v2._V2_INDEX.excluded
    return catalog.filter_coverage(v1, excluded, settings.KB_V2)


class ResearchService:
    """Semantic search over the legal corpus (statutes and judgments) plus
    LLM-based structured analysis of a passage."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self._search_query: tuple[str, str] | None = None    # (query, rewrite), reused by search_judgments

    def _rewrite(self, query: str) -> str:
        if self._search_query is None or self._search_query[0] != query:
            self._search_query = (query, rewrite_for_search(query))
        return self._search_query[1]

    def search_judgments(self, query: str, *, year_from: int | None = None, year_to: int | None = None,
                         court: str | None = None) -> list[JudgmentResult]:
        """Judgments (JUDGMENTS_V2): the best paragraph of each, using the
        same search query as the statute search. Year and court filters apply;
        the statute-only filters (category, jurisdiction, tier) don't."""
        from app.kb import judgment_search
        hits = judgment_search.search(self._rewrite(query), year_from=year_from, year_to=year_to, court=court)
        return [
            JudgmentResult(
                doc_id=h["doc_id"], display_name=h["display_name"], court=h["court"], year=h["year"],
                case_number=h["case_number"], paragraph=h["paragraph"],
                snippet=h["text"][:280] + ("..." if len(h["text"]) > 280 else ""),
                text=h["paragraph_text"], relevance=h["score"], topics=h["topics"],
            )
            for h in hits
        ]

    def search(
        self,
        query: str,
        top_k: int = 10,
        court: str | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        case_type: str | None = None,
        category: str | None = None,
        jurisdiction: str | None = None,
        source_tier: int | None = None,
        include_repealed: bool = False,
    ) -> list[ResearchResult]:
        """Semantic search for statute/corpus passages matching `query`, with optional
        court/year/case_type filters and stricter knowledge-base filters (category,
        jurisdiction, source_tier) applied over a wider candidate pool."""
        embeddings.build_or_load(self.db)
        search_query = self._rewrite(query)
        kb_filters = {"category": category, "jurisdiction": jurisdiction, "source_tier": source_tier,
                      "year_from": year_from, "year_to": year_to}
        if not any(v not in (None, "") for v in kb_filters.values()):
            hits = embeddings.search(
                search_query,
                top_k=top_k,
                filters={
                    "court": court,
                    "year_from": year_from,
                    "year_to": year_to,
                    "case_type": case_type,
                    "include_repealed": include_repealed,
                },
            )
        else:
            # Strict knowledge-base filters: search a wider pool, keep only
            # passages whose law's metadata is known and matches.
            pool = embeddings.search(search_query, top_k=min(50, top_k * 10),
                                     filters={"court": court, "case_type": case_type,
                                              "include_repealed": include_repealed})
            hits = [h for h in (with_kb_metadata(h) for h in pool) if matches_kb_filters(h, kb_filters)][:top_k]

        results: list[ResearchResult] = []
        for h in hits:
            h = with_kb_metadata(h)
            raw_text = embeddings.record_text(h)
            text = _trim_to_sentence(raw_text)
            excerpt = text[:280] + ("..." if len(text) > 280 else "")
            source = embeddings.record_source(h)
            kind = embeddings.record_kind(h)
            title = _friendly_title(source)
            # URL-safe id: prefer existing uuid, else "source__chunkN".
            raw_id = h.get("id")
            stable_id = (
                str(raw_id)
                if raw_id
                else f"{source}__chunk{h.get('chunk_id', 0)}"
            )
            # Use the raw source as the citation for SC judgments (so the
            # user sees both the friendly name *and* the corpus origin).
            citation = h.get("section_number") or ""
            if not citation and source not in _STATUTE_TITLES:
                citation = f"From: {source} (LegalEase corpus)"
            elif source in _STATUTE_TITLES and h.get("section_number"):
                citation = h.get("section_number")
            results.append(
                ResearchResult(
                    id=stable_id,
                    title=title,
                    citation=citation,
                    court=h.get("court"),
                    year=h.get("year"),
                    case_type=kind,
                    excerpt=excerpt,
                    text=text,
                    relevance=round(h.get("relevance", 0.0), 4),
                    section=h.get("section"),
                    heading=h.get("heading"),
                    category=h.get("category"),
                    jurisdiction=h.get("jurisdiction"),
                    source_tier=h.get("source_tier"),
                    source_url=h.get("source_url"),
                    kb_law_id=h.get("kb_law_id"),
                    kb_record_id=h.get("doc_id") if h.get("kb") in ("v2", "scraped") else None,
                )
            )
        return results

    def structured_analysis(
        self,
        text: str,
        *,
        source: str | None = None,
        user_query: str | None = None,
    ) -> StructuredAnalysis:
        """Run a single LLM pass to convert a raw legal passage into a
        structured breakdown (Issue / Findings / Judgment / Legal Basis /
        Relevance). Used by the Research detail page."""
        ai = get_ai_client()
        relevance_hint = (
            f"\nThe user is researching:\n{prompt_guard.user_text(user_query)}"
            if user_query
            else ""
        )
        prompt = (
            "Analyse the following Pakistani legal passage and produce a "
            "structured breakdown. Return exactly these five labelled sections, "
            "each 1-3 sentences, in plain language. Do NOT add any preamble. "
            "Do NOT use AI self-references. The passage is statute text from "
            "LegalEase's library, which holds no court judgments: never cite "
            "case names, law-report citations (PLD, SCMR, MLD or similar) or "
            "any judgment, and cite only sections that appear in the passage.\n\n"
            "Issue: <the legal question or point of law>\n"
            "Findings: <what the statute provides on this point>\n"
            "Judgment: <the operative rule that emerges from the passage>\n"
            "Legal Basis: <the statute and sections in the passage it rests on>\n"
            "Relevance: <how this applies to the user's research>"
            f"{relevance_hint}\n\n"
            f"SOURCE: {source or 'Pakistani legal corpus'}\n"
            f"PASSAGE:\n{prompt_guard.document(text[:6000])}"
        )
        history = [{"role": "user", "content": prompt}]
        raw = ai.chat(history)
        return self._parse_structured(raw)

    @staticmethod
    def _parse_structured(raw: str) -> StructuredAnalysis:
        """Best-effort parse of the labelled LLM output. Each label is
        searched case-insensitively; if a section is missing we fall back to
        a sensible placeholder so the UI doesn't break."""
        import re
        sections = {
            "issue": "",
            "findings": "",
            "judgment": "",
            "legal_basis": "",
            "relevance": "",
        }
        labels = [
            ("issue", r"issue"),
            ("findings", r"findings?"),
            ("judgment", r"judgment|judgement|ruling"),
            ("legal_basis", r"legal\s*basis|basis"),
            ("relevance", r"relevance"),
        ]
        # Labelled headers come as "**Issue**:", "**Issue:**" or "Issue:".
        # A closing ** after the colon is only stripped when the label opened
        # with ** — otherwise "Legal Basis: **Section 2**" would lose the
        # opening marker of its (bold) body.
        pattern = re.compile(
            r"^\s*#*\s*(\*\*)?\s*"
            r"(issue|findings?|judgment|judgement|ruling|legal\s*basis|basis|relevance)"
            r"\s*(?(1)(?:\*\*\s*[:\-]|[:\-]\s*\*\*|[:\-])|[:\-])\s*",
            re.IGNORECASE | re.MULTILINE,
        )
        matches = list(pattern.finditer(raw))
        for n, m in enumerate(matches):
            label = m.group(2).lower().strip()
            end = matches[n + 1].start() if n + 1 < len(matches) else len(raw)
            body = raw[m.end():end].strip()
            for key, rx in labels:
                if re.fullmatch(rx, label, re.IGNORECASE):
                    sections[key] = body
                    break

        # Fallback — if parsing produced nothing useful, dump the raw into Issue
        if not any(sections.values()):
            sections["issue"] = raw.strip()

        return StructuredAnalysis(
            issue=sections["issue"] or "—",
            findings=sections["findings"] or "—",
            judgment=sections["judgment"] or "—",
            legal_basis=sections["legal_basis"] or "—",
            relevance=sections["relevance"] or "—",
            raw=raw.strip(),
        )
