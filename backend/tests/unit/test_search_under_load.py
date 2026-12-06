"""Search under load (app.ai.embeddings.embed_query): a short cache for repeated queries, a
cap on concurrent embeddings, and a 429 (not an unbounded wait) once that cap is full and the
queue timeout passes. Offline: the embedding model itself is never loaded."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from app.ai import embeddings
from app.core.exceptions import SearchOverloaded
from app.main import app
from app.middlewares.auth import get_current_user


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    """Every test starts with an empty cache and a full-capacity semaphore,
    regardless of what other tests (or real searches) left behind."""
    monkeypatch.setattr(embeddings, "_QUERY_CACHE", {})
    monkeypatch.setattr(embeddings, "_SEARCH_SEMAPHORE", threading.Semaphore(embeddings.settings.SEARCH_MAX_CONCURRENT))


def test_a_repeated_query_is_not_re_embedded(monkeypatch):
    calls = []
    monkeypatch.setattr(embeddings, "embed", lambda texts: calls.append(texts) or "vec")
    monkeypatch.setattr(embeddings.settings, "SEARCH_CACHE_TTL_SECONDS", 60)
    v1 = embeddings.embed_query("what is khula")
    v2 = embeddings.embed_query("what is khula")
    assert v1 == v2 == "vec"
    assert len(calls) == 1                                    # the second call hit the cache


def test_the_cache_expires(monkeypatch):
    calls = []
    monkeypatch.setattr(embeddings, "embed", lambda texts: calls.append(texts) or "vec")
    monkeypatch.setattr(embeddings.settings, "SEARCH_CACHE_TTL_SECONDS", 0)   # expired as soon as it's written
    embeddings.embed_query("what is khula")
    embeddings.embed_query("what is khula")
    assert len(calls) == 2


def test_a_different_query_is_not_a_cache_hit(monkeypatch):
    calls = []
    monkeypatch.setattr(embeddings, "embed", lambda texts: calls.append(texts) or "vec")
    embeddings.embed_query("what is khula")
    embeddings.embed_query("what is talaq")
    assert len(calls) == 2


def test_semaphore_full_raises_search_overloaded_with_retry_after(monkeypatch):
    monkeypatch.setattr(embeddings, "_SEARCH_SEMAPHORE", threading.Semaphore(0))   # no slots at all
    monkeypatch.setattr(embeddings.settings, "SEARCH_QUEUE_TIMEOUT", 0.05)
    with pytest.raises(SearchOverloaded) as exc:
        embeddings.embed_query("a brand new question nobody asked before")
    assert exc.value.status_code == 429
    assert exc.value.headers["Retry-After"] == "2"


def test_a_slot_freed_before_the_timeout_still_succeeds(monkeypatch):
    sem = threading.Semaphore(0)
    monkeypatch.setattr(embeddings, "_SEARCH_SEMAPHORE", sem)
    monkeypatch.setattr(embeddings.settings, "SEARCH_QUEUE_TIMEOUT", 1.0)
    monkeypatch.setattr(embeddings, "embed", lambda texts: "vec")
    threading.Timer(0.05, sem.release).start()                 # a slot frees up mid-wait
    assert embeddings.embed_query("another brand new question") == "vec"


def test_search_endpoint_returns_429_with_retry_after_when_overloaded(client, monkeypatch):
    monkeypatch.setattr(embeddings, "_SEARCH_SEMAPHORE", threading.Semaphore(0))
    monkeypatch.setattr(embeddings.settings, "SEARCH_QUEUE_TIMEOUT", 0.05)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1", role="student")
    try:
        r = client.post("/api/v1/research/search", json={"query": "a brand new research question"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert r.status_code == 429
    assert r.headers["Retry-After"] == "2"
    assert r.json()["error"]["code"] == "search_overloaded"
