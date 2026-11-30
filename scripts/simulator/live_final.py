"""Final live round against the REAL model, under ONE hard token cap (default 8,000).

Needs the backend running with GROQ_API_KEY and its output saved to a file (--log), as live_smoke.py.
Run from anywhere:  backend\\venv\\Scripts\\python scripts\\simulator\\live_final.py --log D:\\path\\backend.log

The three checks cannot all fit in 8,000 tokens (about 20,000 are needed), so they run in this order and
the script STOPS BEFORE a call that would pass the cap:
  b) two lawyers: 3 short turns each. The turns are written into the database with canned judge lines
     (no model call); the two feedback calls, one per lawyer, are REAL.
  c) one Urdu hearing, 4 turns (REAL), then its feedback (REAL). Budget for the feedback is reserved first.
  a) an English hearing of 10 turns (REAL) with whatever budget is left (it needs about 8,000 on its own).
For every reply it prints who spoke, what was said, the number of sentences and words, the last character
(code point) and whether a speaker tag or a hyphen is left in the text."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

import requests  # noqa: E402

from app.simulator.db import SessionLocal, init_db  # noqa: E402
from app.simulator.models import SimSession, SimTurn  # noqa: E402

USAGE = re.compile(r"LLM usage: prompt=(\d+) completion=(\d+)")
SENTENCE = re.compile(r"(?<=[.!?\u06d4\u061f])\s+")
TAG_LEFT = re.compile(r"(judge|opposing counsel|counsel)\s*:", re.I)
HEARING = "fam-custody-argument"
LIMIT = {"judge": (2, 45), "counsel": (2, 45)}

HOT_A = ["The child has lived with his mother since the separation and is settled in his school.",
         "The school reports show steady improvement since the separation.",
         "We ask the court to leave custody with the mother and give the father fixed contact."]
HOT_B = ["The father can give Hamza more time and a stable home.",
         "A boy needs his father's guidance as he grows up.",
         "We ask the court to hand custody to the father, with weekend contact for the mother."]
HOT_JUDGE = ["Counsel for the mother, what is the evidence for that?", "Counsel for the father, how do you answer the reports?",
             "Please produce the school reports.", "Counsel for the father, what is your proposal?",
             "Counsel for the mother, state your final request.", "The court will reserve its decision."]
URDU = [
    "عدالت سے گزارش ہے کہ والدین نے آپس میں بات کی مگر اتفاق نہیں ہو سکا؛ ہماری موکلہ بزرگوں کے ذریعے دوبارہ کوشش کو تیار ہے۔",
    "ہم درخواست کرتے ہیں کہ حمزہ ماں کے پاس رہے کیونکہ بچے کی بہتری اسی گھر میں ہے جہاں وہ مطمئن ہے۔",
    "سکول کی رپورٹ کے مطابق علیحدگی کے بعد بچے کی کارکردگی مسلسل بہتر ہوئی ہے۔",
    "جہاں تک دوسری شادی کا تعلق ہے، سوتیلے والد نے بچے کو تحریری طور پر قبول کیا ہے۔",
]
ENGLISH = [
    "My Lady, the parents have tried to talk but could not agree; my client is willing to try again through the elders.",
    "My client asks the court to leave Hamza with his mother, because his welfare is best served where he is settled.",
    "The school report shows steady improvement since the separation.",
    "The stepfather has accepted Hamza in writing, so the remarriage does not harm him.",
    "The father travels about three weeks a month, so he cannot care for the child day to day.",
    "Hamza's paternal grandmother helps when the father is away, but the mother is his main carer.",
    "Objection, My Lady. The father's counsel is asking about the mother's remarriage again, which is irrelevant.",
    "The child's welfare, not the parents' wishes, is the test, and his present home is stable.",
    "We propose regular weekend contact for the father, supervised by the grandmother.",
    "In conclusion, we ask the court to dismiss the application and leave Hamza with his mother.",
]


class Meter:
    """Counts every model call of the whole run, read from the backend's own log."""

    def __init__(self, log: Path, budget: int):
        self.log, self.budget, self.pos, self.total = log, budget, log.stat().st_size, 0
        self.calls: list[dict] = []

    def left(self) -> int:
        return self.budget - self.total

    def take(self, what: str) -> list[tuple[int, int]]:
        time.sleep(0.9)
        with self.log.open("rb") as f:
            f.seek(self.pos)
            chunk = f.read().decode("utf8", "replace")
            self.pos = f.tell()
        found = [(int(a), int(b)) for a, b in USAGE.findall(chunk)]
        self.total += sum(a + b for a, b in found)
        for p, c in found:
            self.calls.append({"what": what, "prompt": p, "completion": c, "total": p + c})
        return found


def check_reply(persona: str, text: str) -> dict:
    sentences = SENTENCE.split(text.strip())
    last = text.rstrip()[-1]
    lim = LIMIT.get(persona)
    return {
        "persona": persona,
        "sentences": len(sentences),
        "words": len(text.split()),
        "last": f"U+{ord(last):04X} {unicodedata.name(last, '?')}",
        "ends_on_a_full_stop_or_mark": last in ".!?\u06d4\u061f",
        "speaker_tag_left_in_text": bool(TAG_LEFT.search(text)),
        "ascii_hyphen_at_end": text.rstrip().endswith("-"),
        "over_limit": bool(lim and (len(sentences) > lim[0] or len(text.split()) > lim[1])),
    }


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
    m = Meter(Path(a.log), a.budget)
    out: dict = {"budget": a.budget, "skipped": [], "replies": [], "feedback": {}}

    def start(scenario: str, language: str = "en", hotseat: bool = False) -> dict:
        r = s.post(f"{a.api}/simulator/sessions", json={"scenario_id": scenario, "language": language, "hotseat": hotseat})
        r.raise_for_status()
        return r.json()

    def show_feedback(label: str, rep: dict) -> None:
        crit = {k: (v["score"], "quote verified" if v["quote_verified"] else "quote not in the user's words / none")
                for k, v in rep["criteria"].items()}
        print(f"   {label}: OVERALL {rep['overall']} ({rep['band']}); answers counted {rep['stats']['user_turns']}")
        print(f"   scores: {crit}")
        print(f"   summary: {rep['summary']}\n   improvements: {rep['improvements']}\n   missed: {rep['missed_points']}")
        out["feedback"][label] = {"overall": rep["overall"], "band": rep["band"], "scores": {k: v[0] for k, v in crit.items()},
                                  "user_turns": rep["stats"]["user_turns"], "summary": rep["summary"]}

    # ------------------------------------------------------------------ (b) two lawyers
    print("=== (b) TWO LAWYERS: 3 turns each (canned judge lines, written to the database) + 2 REAL feedback calls")
    if m.left() < 3300:
        out["skipped"].append("(b)")
        print("BUDGET: skipped (b)")
    else:
        sess = start(HEARING, "en", True)
        sid = sess["id"]
        with SessionLocal() as db:
            idx, j = 1, 0
            for n in range(3):
                for who, line in (("a", HOT_A[n]), ("b", HOT_B[n])):
                    db.add(SimTurn(session_id=sid, idx=idx, speaker="user", text=line, participant=who))
                    db.add(SimTurn(session_id=sid, idx=idx + 1, speaker="ai", persona="judge", text=HOT_JUDGE[j]))
                    idx, j = idx + 2, j + 1
            row = db.get(SimSession, sid)
            row.user_turns = 6
            db.commit()
        r = s.post(f"{a.api}/simulator/sessions/{sid}/end")
        usage = m.take("(b) feedback A and B")
        print(f"   status {r.status_code}; model calls {usage} = {sum(p + c for p, c in usage)} tokens")
        if r.status_code == 200:
            body = r.json()
            for who in ("a", "b"):
                if body["reports"][who]:
                    show_feedback(f"Lawyer {who.upper()}", body["reports"][who])
                else:
                    print(f"   Lawyer {who.upper()}: no report")
        else:
            print("   FAILED:", r.text[:300])

    # ------------------------------------------------------------------ (c) Urdu hearing
    print("\n=== (c) URDU HEARING: 4 turns + Urdu feedback (all REAL)")
    feedback_reserve = 1750
    turn_cost = 900
    if m.left() < turn_cost + feedback_reserve:
        out["skipped"].append("(c)")
        print("BUDGET: skipped (c)")
    else:
        sess = start(HEARING, "ur", False)
        sid = sess["id"]
        print(f"[{sess['turns'][0]['persona']}] {sess['turns'][0]['text']}")
        done = 0
        for n, line in enumerate(URDU, 1):
            if m.left() < turn_cost + feedback_reserve:
                out["skipped"].append(f"(c) Urdu turns {n}-{len(URDU)} (budget kept for the feedback)")
                print(f"BUDGET: stopped before Urdu turn {n}; {m.left()} tokens left are kept for the feedback")
                break
            r = s.post(f"{a.api}/simulator/sessions/{sid}/turns", json={"text": line})
            usage = m.take(f"(c) Urdu turn {n}")
            if r.status_code != 200:
                print(f"turn_cost {n} FAILED: {r.status_code} {r.text[:300]}")
                break
            done += 1
            print(f"\nUSER {n}: {line}\n   tokens {usage} = {sum(p + c for p, c in usage)}")
            for t in r.json()["ai_turns"]:
                chk = check_reply(t["persona"], t["text"])
                print(f"   AI [{t['persona']}]: {t['text']}\n      {chk}")
                out["replies"].append({"phase": "c", "turn": n, **chk, "text": t["text"]})
            time.sleep(7)
        if done and m.left() >= 1500:
            r = s.post(f"{a.api}/simulator/sessions/{sid}/end")
            usage = m.take("(c) Urdu feedback")
            print(f"\n   Urdu feedback: status {r.status_code}; tokens {usage} = {sum(p + c for p, c in usage)}")
            if r.status_code == 200 and r.json()["report"]:
                show_feedback("Urdu session", r.json()["report"])
            else:
                print("   FAILED:", r.text[:300])
        elif done:
            out["skipped"].append("(c) Urdu feedback")

    # ------------------------------------------------------------------ (a) English hearing, what is left
    print("\n=== (a) ENGLISH HEARING, up to 10 turns (REAL), with the budget that is left")
    if m.left() < 900:
        out["skipped"].append("(a) English hearing (all 10 turns)")
        print(f"BUDGET: skipped (a): only {m.left()} tokens left; ten hearing turns need about 8,000")
    else:
        sess = start(HEARING, "en", False)
        sid = sess["id"]
        speakers = []
        for n, line in enumerate(ENGLISH, 1):
            if m.left() < 900:
                out["skipped"].append(f"(a) English turns {n}-10")
                print(f"BUDGET: stopped before English turn {n} ({m.left()} left)")
                break
            r = s.post(f"{a.api}/simulator/sessions/{sid}/turns", json={"text": line})
            usage = m.take(f"(a) English turn {n}")
            if r.status_code != 200:
                print(f"turn_cost {n} FAILED: {r.status_code} {r.text[:300]}")
                break
            print(f"\nUSER {n}: {line}\n   tokens {usage} = {sum(p + c for p, c in usage)}")
            for t in r.json()["ai_turns"]:
                chk = check_reply(t["persona"], t["text"])
                speakers.append(t["persona"])
                print(f"   AI [{t['persona']}]: {t['text']}\n      {chk}")
                out["replies"].append({"phase": "a", "turn": n, **chk, "text": t["text"]})
            time.sleep(6)
        print("   speakers in order:", speakers)

    out["total_tokens"] = m.total
    out["calls"] = m.calls
    print(f"\nPER CALL: {[(c['what'], c['prompt'], c['completion'], c['total']) for c in m.calls]}")
    print(f"TOTAL TOKENS (all calls): {m.total} of hard cap {a.budget}; skipped: {out['skipped'] or 'nothing'}")
    bad = [r for r in out["replies"] if r["over_limit"] or r["speaker_tag_left_in_text"] or r["ascii_hyphen_at_end"]
           or not r["ends_on_a_full_stop_or_mark"]]
    print(f"REPLIES WITH A LENGTH / TAG / HYPHEN / UNFINISHED-SENTENCE PROBLEM: {len(bad)} of {len(out['replies'])}")
    for r in bad:
        print("   ", {k: r[k] for k in ("phase", "turn", "persona", "sentences", "words", "last", "over_limit", "speaker_tag_left_in_text")})
    if a.out:
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
