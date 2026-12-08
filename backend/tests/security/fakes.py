"""Offline stand-ins for every outside call the API can make: the language model (all providers),
the embedding search, OCR, speech-to-text and text-to-speech. install(monkeypatch) patches them all,
so a test can call any route without reaching Groq, Microsoft or a model on disk."""

from __future__ import annotations


class FakeAI:
    enabled = True
    provider = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []      # (method, the text the model was shown)

    def chat(self, history, system="", *, max_tokens=0, reasoning_effort=None, temperature=0.3):
        self.calls.append(("chat", system + "\n" + "\n".join(str(m.get("content", "")) for m in history)))
        return ("This is a fake answer for testing. "
                "It cites nothing and follows the rules of this assistant.")

    def rewrite_search_query(self, query, *, v2=False):
        self.calls.append(("rewrite", query))
        return query

    def summarise(self, text, hint="", *, focus_gaps=False):
        self.calls.append(("summarise", text))
        return "A fake summary of the document."

    def complete_json(self, prompt, system, *, max_tokens, temperature=0.0, reasoning_effort="low"):
        self.calls.append(("json", system + "\n" + prompt))
        return "{}"


class FakeOCR:
    def extract(self, _path):
        return "The tenant shall pay rent of 50,000 rupees each month."


def install(monkeypatch) -> FakeAI:
    fake = FakeAI()
    for target in ("app.ai.client.get_ai_client", "app.ai.query_rewrite.get_ai_client",
                   "app.api.v1.documents.get_ai_client", "app.services.contract_service.get_ai_client",
                   "app.services.legal_chat_service.get_ai_client", "app.services.research_service.get_ai_client",
                   "app.simulator.service.get_ai_client"):
        monkeypatch.setattr(target, lambda: fake)

    from app.ai import embeddings
    monkeypatch.setattr(embeddings, "build_or_load", lambda *_a, **_k: 0)
    monkeypatch.setattr(embeddings, "search", lambda *_a, **_k: [])

    from app.api.v1 import documents as documents_api
    monkeypatch.setattr(documents_api, "get_ocr_service", lambda: FakeOCR())

    from app.simulator import stt, tts

    async def _speak(text, language, role, gender):
        return b"ID3fake-mp3", tts.voice_for(language, role, gender), False
    monkeypatch.setattr(tts, "synthesize", _speak)
    monkeypatch.setattr(stt, "_call", lambda *_a, **_k: "fake transcript")
    # stt.transcribe() refuses with 503 when no key is set, before reaching the faked _call; a
    # placeholder keeps these tests independent of the developer's .env. It is never sent anywhere.
    monkeypatch.setattr(stt.settings, "GROQ_API_KEY", "test-placeholder-not-a-real-key")
    return fake
