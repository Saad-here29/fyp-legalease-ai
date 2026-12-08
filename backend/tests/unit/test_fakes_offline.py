"""The shared security-test fakes must work on a machine with no GROQ_API_KEY (a clean checkout,
or the README's offline test command), not only where a real key happens to be in .env."""

from tests.security import fakes


def test_fake_speech_to_text_works_without_a_groq_key(monkeypatch):
    from app.simulator import stt

    monkeypatch.setattr(stt.settings, "GROQ_API_KEY", "")
    fakes.install(monkeypatch)
    out = stt.transcribe(b"fake-audio", "speech.webm", "en")
    assert out["text"] == "fake transcript"
