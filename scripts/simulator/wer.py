"""Word error rate (WER) of the two speech paths on YOUR recordings. It invents nothing: with no recordings it
only prints how to make them.

    cd backend
    venv\\Scripts\\python ..\\scripts\\simulator\\wer.py FOLDER [--lang ur] [--no-whisper]

FOLDER holds, for every sentence:
    NN.webm (or .wav .ogg .mp3 .m4a)      the recording
    references.tsv                        NN<TAB>the sentence you read (the truth)
    chrome.tsv   (optional)               NN<TAB>what Chrome's own recognition returned for the same recording

Make the folder with scripts/simulator/record_wer_set.html (open it in Chrome): you read 30 sentences, and it
records your voice and Chrome's recognition at the same time and saves everything into a folder you choose.

The two paths:
    Chrome path     the browser's recognition (ur-PK). Chrome cannot be run on a file from a script, so its text
                    comes from chrome.tsv, captured live while you recorded. Shown raw and after the glossary fix.
    Whisper path    each recording is sent to Groq (whisper-large-v3, language=ur): without the glossary prompt,
                    with it, and with it plus the glossary correction. This calls Groq: 2 requests per file, and
                    Groq bills audio seconds (free tier: 20 requests a minute, 7,200 audio seconds an hour), so the
                    script waits between calls.

WER = (substitutions + deletions + insertions) / words in the reference, after the same light normalisation of
both texts (Unicode, Urdu letter variants, punctuation). Lower is better. A file that is missing from a path is
skipped for that path and counted."""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

from app.simulator import glossary_ur  # noqa: E402

AUDIO = (".webm", ".wav", ".ogg", ".mp3", ".m4a", ".flac", ".opus")
PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def words(text: str) -> list[str]:
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = glossary_ur.norm(t)
    t = PUNCT.sub(" ", t.replace("۔", " ").replace("،", " ").replace("؟", " "))
    return t.split()


def edit_distance(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def wer(reference: str, hypothesis: str) -> float:
    ref, hyp = words(reference), words(hypothesis)
    return edit_distance(ref, hyp) / len(ref) if ref else 0.0


def read_tsv(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf8").splitlines():
            if "\t" in line:
                k, v = line.split("\t", 1)
                out[k.strip()] = v.strip()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--lang", default="ur", choices=["ur", "en"])
    ap.add_argument("--no-whisper", action="store_true", help="do not call Groq; score the Chrome text only")
    ap.add_argument("--pause", type=float, default=3.5, help="seconds between Groq calls (20 a minute allowed)")
    args = ap.parse_args()
    folder = Path(args.folder)
    refs = read_tsv(folder / "references.tsv")
    chrome = read_tsv(folder / "chrome.tsv")
    audio = {p.stem: p for p in sorted(folder.iterdir()) if p.suffix.lower() in AUDIO} if folder.is_dir() else {}
    names = [n for n in refs if n in audio or n in chrome]
    if not names:
        print(f"No recordings with references found in {folder}.\n"
              "Open scripts/simulator/record_wer_set.html in Chrome, read your sentences, save into a folder, then run this again.")
        return 1

    rows, sums = [], {}

    def add(path_name: str, name: str, ref: str, hyp: str) -> float:
        w = wer(ref, hyp)
        sums.setdefault(path_name, []).append(w)
        return w

    from app.core.config import settings
    from app.simulator import stt
    use_whisper = not args.no_whisper and (settings.GROQ_API_KEY or "").strip()
    if not args.no_whisper and not use_whisper:
        print("GROQ_API_KEY is not set: the Whisper path is skipped.")
    prompt = glossary_ur.whisper_prompt() if args.lang == "ur" else None
    changed = []

    for name in names:
        ref = refs[name]
        row = {"name": name, "ref": ref}
        if name in chrome:
            row["chrome"] = add("Chrome raw", name, ref, chrome[name])
            fixed, ch = glossary_ur.correct(chrome[name]) if args.lang == "ur" else (chrome[name], [])
            row["chrome+glossary"] = add("Chrome + glossary fix", name, ref, fixed)
            changed += [(name, "chrome", c) for c in ch]
        if use_whisper and name in audio:
            data = audio[name].read_bytes()
            try:
                plain = stt._call(data, audio[name].name, args.lang, None)
                time.sleep(args.pause)
                primed = stt._call(data, audio[name].name, args.lang, prompt)
                time.sleep(args.pause)
            except Exception as e:  # noqa: BLE001
                print(f"{name}: Whisper failed: {type(e).__name__}: {str(e)[:100]}")
                continue
            row["whisper"] = add("Whisper, no prompt", name, ref, plain)
            row["whisper+prompt"] = add("Whisper + glossary prompt", name, ref, primed)
            fixed, ch = glossary_ur.correct(primed) if args.lang == "ur" else (primed, [])
            row["whisper+both"] = add("Whisper + prompt + glossary fix", name, ref, fixed)
            changed += [(name, "whisper", c) for c in ch]
        rows.append(row)

    cols = ["chrome", "chrome+glossary", "whisper", "whisper+prompt", "whisper+both"]
    print(f"\n{'file':<8}" + "".join(f"{c:>17}" for c in cols))
    for r in rows:
        print(f"{r['name']:<8}" + "".join(f"{(format(r[c], '.2f') if c in r else '-'):>17}" for c in cols))
    print("\nMean WER (lower is better)             files   mean WER")
    for k, v in sums.items():
        print(f"  {k:<36} {len(v):>5}   {sum(v) / len(v):.3f}")
    if changed:
        print(f"\nThe glossary changed {len(changed)} words:")
        for name, src, c in changed[:40]:
            print(f"  {name} ({src}): {c['from']} -> {c['to']} (score {c['score']})")
    print(f"\n{len(rows)} files scored. These numbers describe your {len(rows)} recordings only; they are not a benchmark.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
