"""Chat's readiness check (legal_chat_service.send, around the embeddings.build_or_load /
index_v2._V2_INDEX.load call) must look at the index search will actually use -- the v2 index
when KB_V2 is on, the v1 index otherwise -- not always the v1 loader, which is never built
(storage/faiss/legal_corpus.faiss is not shipped). Offline: fake index, fake model."""

from __future__ import annotations

from app.core.security import hash_password
from app.kb import index_v2
from app.models.enums import UserRole
from app.models.user import User
from app.services import legal_chat_service as chat


def _user(db, email):
    u = User(email=email, password_hash=hash_password("x"), full_name="Ready",
             role=UserRole.CLIENT, is_active=True, is_verified=True)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


class _Model:
    def chat(self, history, system=None):
        return "Short answer: khula is at [1]."


def test_kb_v2_index_present_chat_answers(db_session, monkeypatch):
    monkeypatch.setattr(chat.settings, "KB_V2", True)
    monkeypatch.setattr(index_v2._V2_INDEX, "load", lambda: 5)          # a working v2 index
    monkeypatch.setattr(chat, "rewrite_for_search", lambda q: q)
    monkeypatch.setattr(chat, "retrieve_passages", lambda *a, **k: [
        {"source": "Muslim Family Laws Ordinance, 1961", "text": "7. Talaq.", "relevance": 0.8}])
    monkeypatch.setattr(chat, "get_ai_client", lambda: _Model())
    u = _user(db_session, "ready1@gmail.com")
    reply = chat.LegalChatService(db_session).send(u, "What is the procedure for khula in Pakistan?")
    assert reply["response"] != chat.INDEX_NOT_READY["en"]
    assert "[1]" in reply["response"]


def test_no_index_at_all_shows_the_being_built_message(db_session, monkeypatch):
    monkeypatch.setattr(chat.settings, "KB_V2", True)
    monkeypatch.setattr(index_v2._V2_INDEX, "load", lambda: 0)          # no v2 index on disk

    def boom(*_a, **_k):
        raise AssertionError("the model must not be called when the index is empty")
    monkeypatch.setattr(chat, "get_ai_client", lambda: type("M", (), {"chat": boom})())
    u = _user(db_session, "ready2@gmail.com")
    reply = chat.LegalChatService(db_session).send(u, "What is the procedure for khula in Pakistan?")
    assert reply["response"] == chat.INDEX_NOT_READY["en"]


def test_kb_v2_off_with_v1_missing_shows_the_same_message(db_session, monkeypatch):
    monkeypatch.setattr(chat.settings, "KB_V2", False)
    monkeypatch.setattr(chat.embeddings, "build_or_load", lambda *a: 0)  # the real state: v1 index not shipped
    u = _user(db_session, "ready3@gmail.com")
    reply = chat.LegalChatService(db_session).send(u, "What is the procedure for khula in Pakistan?")
    assert reply["response"] == chat.INDEX_NOT_READY["en"]
