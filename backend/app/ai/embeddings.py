"""Embedding model + FAISS index loader (Final Report Algorithm 4).

The canonical builder is `ai-services/corpus_builder/build_corpus.py`. This
module loads the index that builder writes to disk, lazily on first use,
and exposes a `search()` over it.

Metadata format from corpus_builder:
    { source, source_type, chunk_id, text }

Older 12-entry seed index used:
    { id, title, section_number, document_type, court, year, content }

`record_*` helpers below adapt both shapes transparently so the rest of
the codebase doesn't care which one is loaded.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from sqlalchemy.orm import Session

from app.ai.model_loading import MODEL_LOAD_LOCK
from app.core.config import settings
from app.core.exceptions import SearchOverloaded
from app.core.logging import logger

_LOCK = threading.Lock()
_MODEL = None
_INDEX = None
_META: list[dict] = []


# ---- Metadata field helpers (handles both seed + corpus_builder formats) ----

def record_text(m: dict) -> str:
    """The record's body text, from either metadata shape ("text" or "content")."""
    return m.get("text") or m.get("content") or ""


def record_source(m: dict) -> str:
    """Human-readable source name (used in chat citations)."""
    return m.get("source") or m.get("title") or m.get("section_number") or "Unknown"


def record_kind(m: dict) -> str:
    """'statute' / 'judgment' (corpus_builder) or document_type (seed)."""
    return (
        m.get("source_type")
        or m.get("document_type")
        or ""
    ).lower()


# ---- Model + embedding -----------------------------------------------------

def _load_model():
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    # Shared with the NER loader: concurrent `transformers` imports race.
    with MODEL_LOAD_LOCK:
        if _MODEL is None:
            from sentence_transformers import SentenceTransformer
            logger.info(f"Loading embedding model: {settings.EMBEDDING_MODEL_NAME}")
            _MODEL = SentenceTransformer(settings.EMBEDDING_MODEL_NAME)
    return _MODEL


def embed(texts: list[str]):
    """Return (N, dim) float32, L2-normalised — matches the index built by
    corpus_builder (which also normalises)."""
    import numpy as np
    model = _load_model()
    vectors = model.encode(
        texts,
        convert_to_numpy=True,
        show_progress_bar=False,
        normalize_embeddings=True,
    )
    return vectors.astype(np.float32)


# One search query at a time, under load: a short cache for repeated
# questions (many users ask the same thing), and a cap on how many
# embeddings run at once so a traffic spike queues briefly instead of
# piling up every request's model-inference thread.
_SEARCH_SEMAPHORE = threading.Semaphore(settings.SEARCH_MAX_CONCURRENT)
_QUERY_CACHE: dict[str, tuple[float, object]] = {}
_QUERY_CACHE_LOCK = threading.Lock()


def embed_query(query: str):
    """embed([query])'s vector, cached for SEARCH_CACHE_TTL_SECONDS and
    limited to SEARCH_MAX_CONCURRENT concurrent embeddings. A request that
    can't get a slot within SEARCH_QUEUE_TIMEOUT seconds raises
    SearchOverloaded (429 + Retry-After) rather than queueing indefinitely."""
    now = time.monotonic()
    with _QUERY_CACHE_LOCK:
        hit = _QUERY_CACHE.get(query)
        if hit and now - hit[0] < settings.SEARCH_CACHE_TTL_SECONDS:
            return hit[1]
    if not _SEARCH_SEMAPHORE.acquire(timeout=settings.SEARCH_QUEUE_TIMEOUT):
        raise SearchOverloaded()
    try:
        vec = embed([query])
    finally:
        _SEARCH_SEMAPHORE.release()
    with _QUERY_CACHE_LOCK:
        _QUERY_CACHE[query] = (now, vec)
    return vec


# ---- Index loading + search ------------------------------------------------

def _index_paths() -> tuple[Path, Path]:
    idx = Path(settings.FAISS_INDEX_PATH)
    meta = Path(settings.FAISS_METADATA_PATH)
    idx.parent.mkdir(parents=True, exist_ok=True)
    return idx, meta


def build_or_load(_db: Session | None = None) -> int:
    """Load the FAISS index from disk. The corpus_builder script writes the
    canonical index; we do NOT rebuild it from the DB here.

    Returns the number of vectors in the index, or 0 if no index exists yet."""
    global _INDEX, _META
    if _INDEX is not None:
        return _INDEX.ntotal

    with _LOCK:
        if _INDEX is not None:
            return _INDEX.ntotal

        import faiss
        idx_path, meta_path = _index_paths()
        if not (idx_path.exists() and meta_path.exists()):
            # With KB_V2 on, search() never reaches _search_v1 — this v1 index
            # isn't needed, so a missing file here is routine, not a warning.
            log = logger.debug if settings.KB_V2 else logger.warning
            log(
                f"FAISS index not found at {idx_path}. "
                "Run: python ai-services/corpus_builder/build_corpus.py"
            )
            return 0

        logger.info(f"Loading FAISS index from {idx_path}")
        _INDEX = faiss.read_index(str(idx_path))
        with open(meta_path, encoding="utf-8") as f:
            _META = json.load(f)
        logger.info(f"FAISS index ready: {_INDEX.ntotal} vectors")
        return _INDEX.ntotal


def search(query: str, top_k: int, filters: dict | None = None) -> list[dict]:
    """Semantic search the legal corpus. Returns ranked metadata + relevance.

    `filters` is an optional dict: {court, year_from, year_to, case_type}.
    Filters apply post-search since the corpus is small enough.

    With settings.KB_V2 on, the knowledge-base v2 index is searched first
    and merged with this one (app/kb/index_v2.py); off, this is exactly the
    v1 search.
    """
    hint_ids: list[str] = []
    if settings.KB_V2 and settings.QUERY_HINTS:   # kb-v2 C5/C8: retrieval-only search terms and sections
        from app.kb import query_hints
        hint_ids = query_hints.exact_doc_ids(query) if settings.HINT_EXACT_SECTIONS else []
        query = query_hints.expand(query)
    if settings.SCRAPED_V2:              # kb-v2 C3: also the scraped laws (app/kb/scraped.py)
        from app.kb import scraped
        return scraped.merged_search(query, top_k, filters, hint_ids=hint_ids)
    if settings.KB_V2:
        from app.kb import index_v2
        return index_v2.search(query, top_k, filters, hint_ids=hint_ids)
    return _search_v1(query, top_k, filters)


def similarity_threshold() -> float:
    """The score a passage needs to reach the model: KB_V2_THRESHOLD when the
    v2 index is on, RAG_SIMILARITY_THRESHOLD otherwise."""
    return settings.KB_V2_THRESHOLD if settings.KB_V2 else settings.RAG_SIMILARITY_THRESHOLD


def passes_filters(meta: dict, filters: dict | None) -> bool:
    """Whether a result's metadata contradicts none of `filters` (court,
    year range, case_type); missing metadata on the record always passes."""
    # Filters are *exclusive on contradiction only* — a record with
    # no court / no year metadata is KEPT, because absence of
    # metadata in the corpus shouldn't punish the user (the SC
    # judgment archive ships with no per-judgment year info).
    if not filters:
        return True
    court = (filters.get("court") or "").lower()
    ym = filters.get("year_from")
    yM = filters.get("year_to")  # noqa: N806
    case_type = (filters.get("case_type") or "").lower()
    if court:
        rec_court = (meta.get("court") or "").lower()
        if rec_court and court not in rec_court:
            return False
    yr = meta.get("year")
    if yr is not None:
        if ym and yr < ym:
            return False
        if yM and yr > yM:
            return False
    if case_type:
        rec_kind = record_kind(meta).lower()
        if rec_kind and case_type not in rec_kind:
            return False
    return True


def _search_v1(query: str, top_k: int, filters: dict | None = None, *, qvec=None) -> list[dict]:
    if _INDEX is None or _INDEX.ntotal == 0 or not _META:
        return []

    if qvec is None:
        qvec = embed_query(query)
    scores, ids = _INDEX.search(qvec, min(top_k * 3, _INDEX.ntotal))
    raw = [
        (_META[i], float(s))
        for s, i in zip(scores[0], ids[0], strict=True)
        if 0 <= i < len(_META)
    ]

    if filters:
        raw = [(m, s) for m, s in raw if passes_filters(m, filters)]

    return [{**m, "relevance": s} for m, s in raw[:top_k]]


_STATS: dict | None = None


def index_stats() -> dict:
    """{"chunks", "documents"} for the loaded index, so the UI shows the
    real corpus size instead of a hard-coded number that goes stale after
    every rebuild. Counting distinct sources walks all metadata once, so the
    result is cached until `reset()`."""
    global _STATS
    chunks = build_or_load()
    if _STATS is None or _STATS["chunks"] != chunks:
        _STATS = {
            "chunks": chunks,
            "documents": len({record_source(m) for m in _META}) if chunks else 0,
        }
    return _STATS


def reset() -> None:
    """Forget the loaded index — call after rebuilding the corpus."""
    global _INDEX, _META, _STATS
    with _LOCK:
        _INDEX = None
        _META = []
        _STATS = None
