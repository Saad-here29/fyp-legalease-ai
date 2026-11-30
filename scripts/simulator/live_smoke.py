"""Live check of the Practice Simulator against the REAL model, with a token budget.

Needs: the backend running with GROQ_API_KEY set, and its output saved to a file
so the model's own token counts can be read from it ("LLM usage: prompt=.. completion=..").

    cd backend
    venv\\Scripts\\python -m uvicorn app.main:app --port 8010 > ..\\backend_run.log 2>&1     (own window)
    venv\\Scripts\\python ..\\scripts\\simulator\\live_smoke.py --log ..\\backend_run.log

It runs: one English session (a cross-examination, N turns) and one Urdu session
(the same scenario, M turns), each ended for feedback unless --no-urdu-feedback.
It prints every AI reply and the tokens of each call, then the totals, and STOPS
before a call if the running total would pass --budget (default 15000).
The answers it sends are plain test inputs. The app has no code for them."""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

USAGE = re.compile(r"LLM usage: prompt=(\d+) completion=(\d+)")

EN_QUESTIONS = [
    "Madam, how many times did you visit the child last year?",
    "When was the last visit?",
    "Who told you the child was neglected?",
    "Do you know how often he attends school?",
    "Is it correct that you and the mother's family have a dispute over a plot?",
    "Did you see the child's mother with him on your last visit?",
]
UR_QUESTIONS = [
    "آپ نے پچھلے سال بچے سے کتنی بار ملاقات کی؟",
    "آخری ملاقات کب ہوئی تھی؟",
    "آپ کو کس نے بتایا کہ بچے کی دیکھ بھال نہیں ہو رہی؟",
]


class Meter:
    def __init__(self, log: Path, budget: int):
        self.log, self.budget, self.pos, self.total = log, budget, log.stat().st_size, 0

    def take(self) -> list[tuple[int, int]]:
        """Token usage lines written to the log since the last call."""
        time.sleep(0.6)
        with self.log.open("rb") as f:
            f.seek(self.pos)
            chunk = f.read().decode("utf8", "replace")
            self.pos = f.tell()
        found = [(int(a), int(b)) for a, b in USAGE.findall(chunk)]
        self.total += sum(a + b for a, b in found)
        return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8010/api/v1")
    ap.add_argument("--log", required=True, help="the backend's output file")
    ap.add_argument("--budget", type=int, default=15000)
    ap.add_argument("--en-turns", type=int, default=6)
    ap.add_argument("--ur-turns", type=int, default=3)
    ap.add_argument("--no-urdu-feedback", action="store_true")
    ap.add_argument("--out", default="")
    a = ap.parse_args()

    s = requests.Session()
    r = s.post(f"{a.api}/auth/login", json={"email": "demo.student@example.com", "password": "Demo@12345"})
    r.raise_for_status()
    meter = Meter(Path(a.log), a.budget)
    results: dict = {"calls": []}

    def run(language: str, questions: list[str], feedback: bool) -> None:
        sc = s.post(f"{a.api}/simulator/sessions", json={"scenario_id": "fam-custody-xexam", "language": language})
        sc.raise_for_status()
        sid = sc.json()["id"]
        print(f"\n=== {language} session {sid}\nAI: {sc.json()['turns'][0]['text']}")
        for q in questions:
            if meter.total + 1200 > a.budget:
                print(f"BUDGET: stopping before a turn (used {meter.total} of {a.budget})")
                break
            r = s.post(f"{a.api}/simulator/sessions/{sid}/turns", json={"text": q})
            usage = meter.take()
            if r.status_code != 200:
                print("TURN FAILED", r.status_code, r.text[:200])
                results["calls"].append({"language": language, "kind": "turn", "status": r.status_code})
                break
            ai = r.json()["ai_turn"]["text"]
            tok = sum(p + c for p, c in usage)
            print(f"USER: {q}\nAI  : {ai}\n      tokens this turn: {usage} = {tok}")
            results["calls"].append({"language": language, "kind": "turn", "usage": usage, "tokens": tok,
                                     "ai_words": len(ai.split()), "ai_chars": len(ai)})
            time.sleep(8)            # stay well under 8,000 tokens a minute
        if feedback and meter.total + 3000 <= a.budget:
            r = s.post(f"{a.api}/simulator/sessions/{sid}/end")
            usage = meter.take()
            tok = sum(p + c for p, c in usage)
            print(f"FEEDBACK status {r.status_code}, tokens {usage} = {tok}")
            if r.status_code == 200 and r.json().get("report"):
                rep = r.json()["report"]
                print(json.dumps({k: rep[k] for k in ("overall", "band", "summary", "improvements", "missed_points")},
                                 ensure_ascii=False, indent=2))
                print({k: (v["score"], v["quote_verified"]) for k, v in rep["criteria"].items()})
            results["calls"].append({"language": language, "kind": "feedback", "usage": usage, "tokens": tok,
                                     "status": r.status_code})

    run("en", EN_QUESTIONS[: a.en_turns], feedback=True)
    run("ur", UR_QUESTIONS[: a.ur_turns], feedback=not a.no_urdu_feedback)

    def avg(lang: str, kind: str, key: str) -> float | None:
        v = [c[key] for c in results["calls"] if c["language"] == lang and c["kind"] == kind and key in c]
        return round(sum(v) / len(v), 1) if v else None

    results["total_tokens"] = meter.total
    results["summary"] = {
        "english_turn_avg_tokens": avg("en", "turn", "tokens"),
        "urdu_turn_avg_tokens": avg("ur", "turn", "tokens"),
        "english_turn_avg_words": avg("en", "turn", "ai_words"),
        "urdu_turn_avg_words": avg("ur", "turn", "ai_words"),
    }
    print("\nTOTAL TOKENS:", meter.total, "of budget", a.budget)
    print(json.dumps(results["summary"], indent=2))
    if a.out:
        Path(a.out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
