"""Save one REAL audio file for every role, gender and language, so the voices can be listened to.

    cd backend
    venv\\Scripts\\python ..\\scripts\\simulator\\tts_samples.py [output folder]

It calls the same code as the server's /simulator/tts route (app/simulator/tts.py), so it needs the
internet. Files go to docs/demo_audio/ by default; it prints each file's size and the voice used."""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

from app.simulator import tts  # noqa: E402

SAMPLES = {
    "en": {
        "judge": "Counsel, the court must first ask whether the parents can reconcile. What is your client's position?",
        "reader": "All rise. The court is in session.",
        "counsel": "My Lady, the mother has remarried, and that changes the home.",
        "witness": "I visited him twice last year, the last time about eight months ago.",
        "opposing_party": "I only want what is best for my son.",
        "client": "Thank you for coming. I cannot continue this marriage.",
    },
    "ur": {
        "judge": "وکیل صاحب، عدالت سب سے پہلے پوچھتی ہے کہ کیا فریقین میں صلح ہو سکتی ہے؟",
        "reader": "سب کھڑے ہو جائیں۔ عدالت کی کارروائی شروع ہوتی ہے۔",
        "counsel": "جناب عالی، ماں نے دوسری شادی کر لی ہے۔",
        "witness": "میں نے پچھلے سال بچے سے دو بار ملاقات کی ہے۔",
        "opposing_party": "میں صرف اپنے بیٹے کی بہتری چاہتا ہوں۔",
        "client": "آپ کا شکریہ، میں یہ شادی مزید نہیں چلا سکتی۔",
    },
}


async def main(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    rows, failed = [], 0
    for lang, by_role in SAMPLES.items():
        for role, text in by_role.items():
            for gender in tts.GENDERS:
                t0 = time.time()
                try:
                    audio, voice, hit = await tts.synthesize(text, lang, role, gender)
                except Exception as e:  # noqa: BLE001
                    print(f"FAILED {lang} {role} {gender}: {type(e).__name__}: {e}")
                    failed += 1
                    continue
                name = f"{lang}_{role}_{gender}_{voice.name}.mp3"
                (out / name).write_bytes(audio)
                rows.append((name, len(audio), voice, hit, time.time() - t0))
                print(f"{name:<52} {len(audio):>8,} bytes  rate {voice.rate:>4} pitch {voice.pitch:>5}  "
                      f"{'cache' if hit else 'fetched in %.1fs' % (time.time() - t0)}")
    print(f"\n{len(rows)} files, {sum(r[1] for r in rows):,} bytes in total, {failed} failed, folder {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else BACKEND.parent / "docs" / "demo_audio"
    raise SystemExit(asyncio.run(main(folder)))
