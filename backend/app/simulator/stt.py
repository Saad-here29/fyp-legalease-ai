"""Server-side speech to text: Whisper large-v3 on Groq.

The browser records the user's voice while the button is held (hold-to-talk), posts the audio here, and gets
the words back for the editable box. For Urdu the call is made with language=ur and a prompt of legal terms
(glossary_ur.whisper_prompt()), and the transcript is then corrected against the glossary with a fuzzy match
(glossary_ur.correct()); what was changed is returned so the screen can show it.

This is the SECOND speech path. The first is the browser's own recognition (Chrome ur-PK), which stays as the
fallback; the user chooses in the setup screen. The audio is sent to Groq for transcription and is not stored.

Groq's documented limits (console.groq.com/docs/speech-to-text and /docs/rate-limits, read 2026-11-30; the
pages disagree with each other in places, so treat them as indicative):
  * file size: 25 MB on the free tier, 100 MB on the developer tier (the playground says 19.5 MB);
  * formats: flac, mp3, mp4, mpeg, mpga, m4a, ogg, opus, wav, webm;
  * whisper-large-v3, free tier: 20 requests a minute, 2,000 a day, 7,200 audio seconds an hour, 28,800 a day.
This code refuses anything over MAX_BYTES (5 MB) itself: a 30 s recording is a few hundred kilobytes."""

from __future__ import annotations

from app.core.config import settings
from app.core.exceptions import AppException, ValidationFailed
from app.core.logging import logger
from app.simulator import glossary_ur

MODEL = "whisper-large-v3"
MAX_BYTES = 5 * 1024 * 1024
ALLOWED = ("webm", "ogg", "opus", "wav", "mp3", "m4a", "mp4", "flac", "mpeg", "mpga")


class STTUnavailable(AppException):
    """Raised when the Groq Whisper call fails or the audio is rejected (too large, bad format)."""

    status_code = 503
    code = "stt_unavailable"
    message = "Server speech recognition is not available right now."
    hint = "Switch to the browser's own recognition in the setup screen, or type your answer."


def _call(audio: bytes, filename: str, language: str, prompt: str | None) -> str:
    """One Whisper request. Split out so tests can replace it; they never reach Groq."""
    from openai import OpenAI  # the same SDK the rest of the app uses for Groq

    client = OpenAI(api_key=settings.GROQ_API_KEY, base_url="https://api.groq.com/openai/v1", timeout=40)
    kwargs = {"model": MODEL, "file": (filename, audio), "language": language, "temperature": 0, "response_format": "json"}
    if prompt:
        kwargs["prompt"] = prompt
    return client.audio.transcriptions.create(**kwargs).text


def transcribe(audio: bytes, filename: str, language: str, fix: bool = True) -> dict:
    """{"text", "raw", "changes", "language", "model", "bytes"}. `text` is the corrected transcript."""
    if language not in ("en", "ur"):
        raise ValidationFailed(message="Language must be 'en' or 'ur'.", hint="Choose English or Urdu.")
    ext = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    if ext not in ALLOWED:
        raise ValidationFailed(message="That audio format is not supported.", hint=f"Use one of: {', '.join(ALLOWED)}.")
    if not audio:
        raise ValidationFailed(message="No audio was received.", hint="Hold the button while you speak.")
    if len(audio) > MAX_BYTES:
        raise ValidationFailed(message="That recording is too long.", hint="Courtroom answers are short: speak for up to 30 seconds.")
    if not (settings.GROQ_API_KEY or "").strip():
        raise STTUnavailable(message="The AI service is not set up.", hint="Add GROQ_API_KEY to backend/.env, or use the browser recognition.")
    prompt = glossary_ur.whisper_prompt() if language == "ur" else None
    try:
        raw = _call(audio, filename, language, prompt)
    except Exception as e:  # noqa: BLE001  (rate limit, network, service error: one plain message)
        logger.warning(f"Whisper call failed: {type(e).__name__}: {str(e)[:160]}")
        limited = "429" in str(e) or "rate" in type(e).__name__.lower()
        raise STTUnavailable(
            message="Server speech recognition is busy." if limited else STTUnavailable.message,
            hint="Wait a minute and hold the button again, or switch to browser recognition.",
        ) from e
    raw = " ".join((raw or "").split())
    text, changes = glossary_ur.correct(raw) if (language == "ur" and fix) else (raw, [])
    return {"text": text, "raw": raw, "changes": changes, "language": language, "model": MODEL, "bytes": len(audio)}
