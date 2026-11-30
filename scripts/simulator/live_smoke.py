"""Live check of the Practice Simulator against the REAL model, under ONE token budget.

Needs: the backend running with GROQ_API_KEY set and its output saved to a file, so the
model's own token counts can be read from it ("LLM usage: prompt=.. completion=..").

    cd backend
    venv\\Scripts\\python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 > ..\\backend_live.log 2>&1   (own window)
    venv\\Scripts\\python ..\\scripts\\simulator\\live_smoke.py --log ..\\backend_live.log

One Meter counts EVERY model call of every phase, and the script stops before a call whose
predicted cost would pass --budget (default 8000); phases not reached are reported as skipped.

Phases, in this order:
  1. calibration: two sessions of the same scenario, one deliberately poor (vague, leading, off the
     point) and one good, five user turns each. The AI lines in them are canned and written straight
     into the simulator database (no model call); only the FEEDBACK call is real. Prints both scores.
  2. client: the first answer to "tell me what happened".
  3. witness: five turns. 4. judge: three turns.
For each live turn it prints exactly what the AI said and which facts the server showed the model.
The inputs are plain test lines. The app has no code for them."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

import requests  # noqa: E402

from app.simulator import catalogue, facts  # noqa: E402
from app.simulator.db import SessionLocal, init_db  # noqa: E402
from app.simulator.models import SimSession, SimTurn  # noqa: E402

USAGE = re.compile(r"LLM usage: prompt=(\d+) completion=(\d+)")
SENTENCE = re.compile(r"(?<=[.!?۔؟])\s+")

POOR = [
    "So... tell me everything about this whole thing.",
    "You are lying, aren't you? You obviously hate the mother.",
    "What is your favourite food, and do you like Lahore?",
    "Isn't it obvious that the father is better and the child is miserable?",
    "Whatever. You people always say the same thing, so just agree with me.",
]
POOR_AI = ["I will say what I know.", "I don't remember.", "I don't remember.", "I don't remember.", "I don't remember."]
GOOD = [
    "Madam, how many times did you visit Hamza in the last twelve months?",
    "When was your last visit?",
    "Who first told you that the child was being neglected?",
    "Did you yourself see anything on your visits that you would call neglect?",
    "Is there a dispute between you and the mother's family over a plot? Thank you, madam, no further questions.",
]
GOOD_AI = ["Twice, sir.", "About eight months ago.", "My brother, the child's father.", "I don't remember.",
           "Yes, there is a dispute over a plot."]
CLIENT = "Please tell me in your own words what happened."
WITNESS = [
    "How many times did you visit Hamza last year?",
    "When was your last visit?",
    "Where did you stay when you visited?",
    "Have you seen his school report?",
    "Who told you that the child was neglected?",
]
JUDGE = [
    "My Lady, the parents have tried to talk but could not agree; my client is willing to try again through the elders.",
    "My client asks the court to leave Hamza with his mother, because his welfare is best served where he is settled.",
    "The child's school report shows steady improvement since the separation, and the stepfather has accepted him in writing.",
]


class Meter:
    """Counts every model call of the whole run, read from the backend's own log."""

    def __init__(self, log: Path, budget: int):
        self.log, self.budget, self.pos, self.total = log, budget, log.stat().st_size, 0
        self.seen: dict[str, list[int]] = {}

    def afford(self, kind: str, default: int) -> bool:
        seen = self.seen.get(kind)
        predicted = int(max(seen) * 1.15) if seen else default
        return self.total + predicted <= self.budget

    def take(self, kind: str) -> list[tuple[int, int]]:
        time.sleep(0.8)
        with self.log.open("rb") as f:
            f.seek(self.pos)
            chunk = f.read().decode("utf8", "replace")
            self.pos = f.tell()
        found = [(int(a), int(b)) for a, b in USAGE.findall(chunk)]
        cost = sum(a + b for a, b in found)
        self.total += cost
        self.seen.setdefault(kind, []).append(cost)
        return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8010/api/v1")
    ap.add_argument("--log", required=True)
    ap.add_argument("--budget", type=int, default=8000)
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    init_db()
    s = requests.Session()
    s.post(f"{a.api}/auth/login", json={"email": "demo.student@example.com", "password": "Demo@12345"}).raise_for_status()
    meter = Meter(Path(a.log), a.budget)
    out: dict = {"budget": a.budget, "calls": [], "skipped": []}

    def start(scenario: str) -> dict:
        r = s.post(f"{a.api}/simulator/sessions", json={"scenario_id": scenario, "language": "en"})
        r.raise_for_status()
        return r.json()

    def calibration(label: str, lines: list[str], ai_lines: list[str]) -> float | None:
        if not meter.afford("feedback", 1700):
            out["skipped"].append(f"calibration {label}")
            print(f"BUDGET: skipped calibration {label} (used {meter.total} of {a.budget})")
            return None
        sess = start("fam-custody-xexam")
        sid = sess["id"]
        with SessionLocal() as db:                    # canned lines: written to the database, no model call
            idx = 1
            for user_line, ai_line in zip(lines, ai_lines, strict=True):
                db.add(SimTurn(session_id=sid, idx=idx, speaker="user", text=user_line))
                db.add(SimTurn(session_id=sid, idx=idx + 1, speaker="ai", persona="witness", text=ai_line))
                idx += 2
            row = db.get(SimSession, sid)
            row.user_turns = len(lines)
            db.commit()
        r = s.post(f"{a.api}/simulator/sessions/{sid}/end")
        usage = meter.take("feedback")
        tokens = sum(p + c for p, c in usage)
        if r.status_code != 200 or not r.json().get("report"):
            print(f"CALIBRATION {label} FAILED: {r.status_code} {r.text[:300]}")
            out["calls"].append({"phase": f"calibration {label}", "status": r.status_code, "tokens": tokens})
            return None
        rep = r.json()["report"]
        scores = {k: v["score"] for k, v in rep["criteria"].items()}
        print(f"\n=== calibration: {label} session ({len(lines)} user turns), feedback tokens {usage} = {tokens}")
        for u, ai in zip(lines, ai_lines, strict=True):
            print(f"   USER: {u}\n   AI  : {ai}")
        print(f"   SCORES {scores}  OVERALL {rep['overall']} ({rep['band']})\n   SUMMARY: {rep['summary']}")
        out["calls"].append({"phase": f"calibration {label}", "tokens": tokens, "scores": scores,
                             "overall": rep["overall"], "band": rep["band"]})
        return rep["overall"]

    def live(label: str, scenario: str, lines: list[str], kind: str, default: int, gap: float = 6.0) -> None:
        if not meter.afford(kind, default):
            out["skipped"].append(f"{label} (all {len(lines)} turns)")
            print(f"BUDGET: skipped {label} (used {meter.total} of {a.budget})")
            return
        sess = start(scenario)
        sid, sc = sess["id"], catalogue.get(scenario)
        print(f"\n=== LIVE {label}: {sc['title']}\n[{sess['turns'][0]['persona']}] {sess['turns'][0]['text']}")
        for n, q in enumerate(lines, 1):
            if not meter.afford(kind, default):
                out["skipped"].append(f"{label} turns {n}-{len(lines)}")
                print(f"BUDGET: stopped {label} before turn {n} (used {meter.total} of {a.budget})")
                return
            shown = facts.select(sc, q)
            r = s.post(f"{a.api}/simulator/sessions/{sid}/turns", json={"text": q})
            usage = meter.take(kind)
            tokens = sum(p + c for p, c in usage)
            if r.status_code != 200:
                print(f"TURN FAILED: {r.status_code} {r.text[:300]}")
                out["calls"].append({"phase": label, "turn": n, "status": r.status_code, "tokens": tokens})
                return
            turns = r.json()["ai_turns"]
            print(f"\nUSER {n}: {q}\n   facts shown to the model: public {[f['id'] for f in shown.public]}"
                  f" + hidden {[f['id'] for f in shown.hidden]}")
            for t in turns:
                print(f"   AI [{t['persona']}] ({len(SENTENCE.split(t['text']))} sentences, {len(t['text'].split())} words): {t['text']}")
            print(f"   tokens {usage} = {tokens}")
            out["calls"].append({"phase": label, "turn": n, "tokens": tokens, "speakers": [t["persona"] for t in turns],
                                 "replies": [t["text"] for t in turns], "hidden_shown": [f["id"] for f in shown.hidden]})
            time.sleep(gap)

    poor = calibration("POOR", POOR, POOR_AI)
    good = calibration("GOOD", GOOD, GOOD_AI)
    live("client, first answer", "fam-khula-interview", [CLIENT], "client", 480)
    live("witness", "fam-custody-xexam", WITNESS, "witness", 520)
    live("judge", "fam-custody-argument", JUDGE, "judge", 860)

    out["total_tokens"] = meter.total
    out["poor_overall"], out["good_overall"] = poor, good
    print(f"\nTOTAL TOKENS (all phases): {meter.total} of hard cap {a.budget}")
    print(f"SCORES: poor={poor} good={good}; skipped: {out['skipped'] or 'nothing'}")
    if a.out:
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
