"""The simulator backend with a CANNED AI, for testing the screens without spending model tokens.

    cd backend
    venv\\Scripts\\python ..\\scripts\\simulator\\fake_ai_server.py            (port 8011)

It is the real app with ONE change: the AI client is replaced by a fake that returns scripted
replies (and scripted feedback). Nothing here calls any model. Use it to check layouts, speaker
highlighting, sounds and the two-lawyer flow; anything said by "the AI" in this mode is canned
and proves nothing about the model. It uses its own simulator database file, so your demo
sessions are not touched. Not part of the product."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))
PORT = int(os.environ.get("FAKE_AI_PORT", "8011"))
os.environ["SIMULATOR_DATABASE_URL"] = "sqlite:///./storage/simulator/simulator_canned.db"
os.environ.setdefault("CORS_ORIGINS", "http://127.0.0.1:5184,http://localhost:5184")
os.environ.setdefault("NER_ENABLED", "false")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

import uvicorn  # noqa: E402

import app.simulator.service as service  # noqa: E402
from app.main import app  # noqa: E402

HEARING = [
    "JUDGE: Please produce the school reports. OPPOSING COUNSEL: The father says a boy needs his father.",
    "JUDGE: Noted. Please proceed with your argument.",
    "OPPOSING COUNSEL: My Lady, the mother has remarried, and that changes the home.",
    "JUDGE: What is the evidence for that, counsel?",
]
HOTSEAT = [
    "Counsel for the mother, what is the evidence for that?",
    "Counsel for the father, how do you answer the school reports?",
    "Please produce the written acceptance of the stepfather.",
    "Counsel, keep to the child's welfare.",
]
URDU_HEARING = [
    "JUDGE: عدالت کو سکول کی رپورٹیں پیش کریں۔ OPPOSING COUNSEL: والد کہتے ہیں کہ بیٹے کو باپ کی ضرورت ہے۔",
    "JUDGE: ٹھیک ہے، اپنے دلائل جاری رکھیں۔",
    "OPPOSING COUNSEL: جناب عالی، ماں نے دوسری شادی کر لی ہے۔",
]
TALKER = {
    "en": ["I visited him twice last year.", "It was about eight months ago.", "I don't remember.", "My brother told me."],
    "ur": ["جی، میں پچھلے سال دو بار ملی ہوں۔", "آخری ملاقات آٹھ ماہ پہلے ہوئی تھی۔", "مجھے یاد نہیں۔", "یہ بات مجھے بھائی نے بتائی تھی۔"],
}


def feedback(prompt: str) -> str:
    weak = "The user played: Counsel for the father" in prompt
    s = [5, 4, 5, 4, 6] if weak else [7, 6, 8, 7, 8]
    names = ["legal_accuracy", "structure", "clarity", "relevance", "etiquette"]
    return json.dumps({
        "scores": {n: {"score": v, "quote": "", "comment": f"Canned comment for {n}."} for n, v in zip(names, s, strict=True)},
        "strengths": ["Canned: spoke in short sentences."], "improvements": ["Canned: open with the relief you ask for."],
        "missed_points": ["Canned: none."], "summary": "Canned feedback for a screen test, not a real marking."})


class CannedAI:
    enabled = True

    def __init__(self) -> None:
        self.n = 0

    def chat(self, history, system="", *, max_tokens=0, reasoning_effort=None, temperature=0.3):
        self.n += 1
        last = (history[-1]["content"] if history else "").lower()
        asked = sum(1 for h in history if h["role"] == "user") - 1        # which answer of the user this is, from 0
        if system.startswith("You are a patient coach"):
            return "Ask one short question about the first thing she said."
        if "Announce the court's order" in system:
            return ("JUDGE: Hamza shall remain with his mother for now. The father shall have contact every second "
                    "weekend. Both parents shall keep to this until the next date.") if "Urdu script" not in system                 else "JUDGE: حمزہ فی الحال ماں کے پاس رہے گا۔ والد ہر دوسرے ہفتے ملاقات کر سکیں گے۔"
        if "LAWYER A is" in system:
            return "Sustained. Counsel, please rephrase." if "objection" in last or "اعتراض" in last \
                else HOTSEAT[self.n % len(HOTSEAT)]
        if "OPPOSING COUNSEL" in system:
            if "objection" in last or "اعتراض" in last:
                return "JUDGE: Sustained. Please rephrase the question."
            lines = URDU_HEARING if "Urdu script" in system else HEARING
            return lines[asked % len(lines)]       # the first answer gets two speakers in one reply
        lang = "ur" if "Urdu script" in system else "en"
        return TALKER[lang][self.n % len(TALKER[lang])]

    def complete_json(self, prompt, system, *, max_tokens, temperature=0.0, reasoning_effort="low"):
        return feedback(prompt)


service.get_ai_client = lambda: CannedAI()

import app.simulator.stt as stt  # noqa: E402

# Whisper is canned too here: a fixed Urdu line with one misspelt legal term, to test the screen's flow.
stt._call = lambda audio, filename, language, prompt: ("میری موکلہ خولہ چاہتی ہے" if language == "ur" else "my client wants to talk")

if __name__ == "__main__":
    print(f"Canned-AI simulator backend on http://127.0.0.1:{PORT} (no model is called)")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
