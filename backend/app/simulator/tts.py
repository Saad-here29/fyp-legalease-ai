"""Server-side text to speech for the simulator, with the edge-tts package.

edge-tts uses Microsoft's online "read aloud" voices: the text of each line (invented courtroom
dialogue, never an account detail) is sent to that service, so the server needs the internet. Audio is
cached on disk by text and voice, so a line that was spoken once is never fetched again.

Each role has its own voice. English has many voices; Urdu has only four (ur-PK-UzmaNeural,
ur-PK-AsadNeural, ur-IN-GulNeural, ur-IN-SalmanNeural), so the Urdu roles are also told apart by pitch
and speed. The names below were read from edge-tts 7.4.2's own voice list (edge_tts.list_voices()).

If the service cannot be reached the route says so plainly (503) and the screen falls back to the
browser's own voice and tells the user."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings
from app.core.exceptions import AppException
from app.core.logging import logger

ROLES = ("judge", "reader", "counsel", "opposing_party", "witness", "client")
LANGUAGES = ("en", "ur")
GENDERS = ("f", "m")
MAX_CHARS = 700


class TTSUnavailable(AppException):
    """Raised when edge-tts cannot be reached to synthesize a line."""

    status_code = 503
    code = "tts_unavailable"
    message = "The server voice could not be reached."
    hint = "The browser's own voice will be used if it has one; otherwise read the text on screen."


@dataclass(frozen=True)
class Voice:
    """An edge-tts voice name with the rate and pitch offsets used to tell two roles apart."""

    name: str
    rate: str = "+0%"
    pitch: str = "+0Hz"


# (language, role, gender) -> voice. Every English role has its own voice for each gender.
VOICES: dict[tuple[str, str, str], Voice] = {
    # ---- English
    ("en", "judge", "f"): Voice("en-GB-SoniaNeural", "-4%"),
    ("en", "judge", "m"): Voice("en-GB-RyanNeural", "-4%"),
    ("en", "reader", "f"): Voice("en-IN-NeerjaNeural", "+2%"),
    ("en", "reader", "m"): Voice("en-IN-PrabhatNeural", "+2%"),
    ("en", "counsel", "f"): Voice("en-GB-LibbyNeural", "+4%"),
    ("en", "counsel", "m"): Voice("en-GB-ThomasNeural", "+2%"),
    ("en", "witness", "f"): Voice("en-US-JennyNeural", "-2%"),
    ("en", "witness", "m"): Voice("en-US-GuyNeural", "-2%"),
    ("en", "opposing_party", "f"): Voice("en-US-AriaNeural", "+0%"),
    ("en", "opposing_party", "m"): Voice("en-US-AndrewNeural", "+0%"),
    ("en", "client", "f"): Voice("en-US-AvaNeural", "-2%"),
    ("en", "client", "m"): Voice("en-US-BrianNeural", "-2%"),
    # ---- Urdu: four voices, so pitch and speed separate the roles
    ("ur", "judge", "f"): Voice("ur-PK-UzmaNeural", "-6%", "-4Hz"),
    ("ur", "judge", "m"): Voice("ur-PK-AsadNeural", "-8%", "-6Hz"),
    ("ur", "reader", "f"): Voice("ur-IN-GulNeural", "+4%", "+4Hz"),
    ("ur", "reader", "m"): Voice("ur-IN-SalmanNeural", "+4%", "+2Hz"),
    ("ur", "counsel", "f"): Voice("ur-IN-GulNeural", "+0%", "-6Hz"),
    ("ur", "counsel", "m"): Voice("ur-IN-SalmanNeural", "+0%", "-6Hz"),
    ("ur", "witness", "f"): Voice("ur-PK-UzmaNeural", "-2%", "+6Hz"),
    ("ur", "witness", "m"): Voice("ur-PK-AsadNeural", "-2%", "+4Hz"),
    ("ur", "opposing_party", "f"): Voice("ur-PK-UzmaNeural", "+4%", "+10Hz"),
    ("ur", "opposing_party", "m"): Voice("ur-PK-AsadNeural", "+4%", "+9Hz"),
    ("ur", "client", "f"): Voice("ur-IN-GulNeural", "-2%", "+8Hz"),
    ("ur", "client", "m"): Voice("ur-IN-SalmanNeural", "-2%", "+8Hz"),
}


def voice_for(language: str, role: str, gender: str) -> Voice:
    """The voice for (language, role, gender), falling back to "m" for an unrecognised gender. Raises
    ValueError if no voice is mapped for the combination."""
    key = (language, role, gender if gender in GENDERS else "m")
    if key not in VOICES:
        raise ValueError(f"no voice for {key}")
    return VOICES[key]


def clean_text(text: str) -> str:
    """What is spoken: no markdown, no stage directions, one line, at most MAX_CHARS."""
    t = (text or "").replace("**", "").replace("__", "").replace("`", "")
    t = re.sub(r"\*[^*\n]{1,80}\*", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:MAX_CHARS]


def cache_dir() -> Path:
    """The on-disk TTS cache directory, created if it does not already exist."""
    d = Path(settings.SIMULATOR_TTS_CACHE_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_path(text: str, voice: Voice) -> Path:
    """The cache file path for this exact text and voice (name, rate and pitch all affect the key)."""
    key = hashlib.sha256(f"{voice.name}|{voice.rate}|{voice.pitch}|{text}".encode()).hexdigest()
    return cache_dir() / f"{key}.mp3"


async def _fetch(text: str, voice: Voice) -> bytes:
    import edge_tts  # imported here so the rest of the app starts without it

    communicate = edge_tts.Communicate(text, voice.name, rate=voice.rate, pitch=voice.pitch)
    chunks = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            chunks.extend(chunk["data"])
    if not chunks:
        raise RuntimeError("the service returned no audio")
    return bytes(chunks)


async def synthesize(text: str, language: str, role: str, gender: str) -> tuple[bytes, Voice, bool]:
    """(mp3 bytes, the voice used, whether it came from the cache)."""
    spoken = clean_text(text)
    if not spoken:
        raise ValueError("nothing to say")
    voice = voice_for(language, role, gender)
    path = cache_path(spoken, voice)
    started = time.monotonic()
    if path.exists() and path.stat().st_size > 0:
        logger.info(f"Simulator TTS: {time.monotonic() - started:.2f}s (cache hit, {role})")
        return path.read_bytes(), voice, True
    # The service drops some requests at random (seen with the Urdu voices), so try up to three times:
    # as configured, then with plain speed and pitch, then as configured again.
    plain = Voice(voice.name)
    last: Exception | None = None
    audio = b""
    for attempt, v in enumerate((voice, plain, voice)):
        try:
            audio = await asyncio.wait_for(_fetch(spoken, v), timeout=settings.SIMULATOR_TTS_TIMEOUT)
            break
        except Exception as e:  # noqa: BLE001  (network, timeout, service errors: one plain message)
            last = e
            logger.warning(f"TTS attempt {attempt + 1} failed ({v.name} {v.rate} {v.pitch}): {type(e).__name__}")
            await asyncio.sleep(0.4)
    if not audio:
        logger.info(f"Simulator TTS: {time.monotonic() - started:.2f}s (failed, {role})")
        raise TTSUnavailable(
            message="The server voice could not be reached.",
            hint=f"{type(last).__name__}. The browser's own voice will be used if it has one; otherwise read the text.",
        ) from last
    tmp = path.with_suffix(".part")
    tmp.write_bytes(audio)
    tmp.replace(path)
    logger.info(f"Simulator TTS: {time.monotonic() - started:.2f}s (fetched, {role})")
    return audio, voice, False
