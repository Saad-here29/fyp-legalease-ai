"""ASGI app for load testing only (Part D): every call that would reach Groq/OpenAI/Gemini is
patched to an instant fake BEFORE app.main is imported, so `uvicorn scripts.dev.load_test_app:app`
(single or multi-worker — each worker re-imports this module fresh) never makes a real LLM call,
while everything else (auth, the database, embedding search over the real FAISS index, rate
limiting) runs exactly as in production.

    cd backend
    ..\venv\Scripts\python -m uvicorn scripts.dev.load_test_app:app --port 8201 --workers 1
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("NER_ENABLED", "false")


class _FakeAI:
    enabled = True
    provider = "fake"

    def chat(self, history, system="", *, max_tokens=0, reasoning_effort=None, temperature=0.3):
        return "This is a fake answer for load testing. It cites nothing."

    def rewrite_search_query(self, query, *, v2=False):
        return query

    def summarise(self, text, hint="", *, focus_gaps=False):
        return "A fake summary of the document."

    def complete_json(self, prompt, system, *, max_tokens, temperature=0.0, reasoning_effort="low"):
        return "{}"


class _FakeOCR:
    def extract(self, _path):
        return "The tenant shall pay rent of 50,000 rupees each month."


_fake_ai = _FakeAI()
for target in ("app.ai.client.get_ai_client", "app.ai.query_rewrite.get_ai_client",
               "app.api.v1.documents.get_ai_client", "app.services.contract_service.get_ai_client",
               "app.services.legal_chat_service.get_ai_client", "app.services.research_service.get_ai_client",
               "app.simulator.service.get_ai_client"):
    mod_name, attr = target.rsplit(".", 1)
    import importlib
    mod = importlib.import_module(mod_name)
    setattr(mod, attr, lambda: _fake_ai)

from app.api.v1 import documents as _documents_api  # noqa: E402
_documents_api.get_ocr_service = lambda: _FakeOCR()

from app.simulator import stt as _stt, tts as _tts  # noqa: E402


async def _fake_speak(text, language, role, gender):
    return b"ID3fake-mp3", _tts.voice_for(language, role, gender), False


_tts.synthesize = _fake_speak
_stt._call = lambda *a, **k: "fake transcript"

from app.main import app  # noqa: E402
