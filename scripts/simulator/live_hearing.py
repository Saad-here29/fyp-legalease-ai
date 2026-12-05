"""Live check of the courtroom hearing flow against the REAL model, in-process, under a hard token cap.

    cd backend
    venv\\Scripts\\python ..\\scripts\\simulator\\live_hearing.py [--cap-en 8000] [--cap-ur 4000]

It uses the real service and the real AI client (GROQ_API_KEY in backend/.env) with a throw-away in-memory
database, and counts every model call from the client's "LLM usage" log line. It stops BEFORE a call that
could pass the cap. Printed for every reply: who spoke, the words, sentences, and whether a tag was left."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))
sys.stdout.reconfigure(encoding="utf8")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.logging import logger  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.simulator import models  # noqa: F401,E402
from app.simulator.db import SimBase  # noqa: E402
from app.simulator.service import SimulatorService  # noqa: E402

USAGE = re.compile(r"LLM usage: prompt=(\d+) completion=(\d+)")
SENT = re.compile(r"(?<=[.!?۔؟])\s+")
TAG = re.compile(r"(judge|opposing (counsel|party)|counsel)\s*:", re.I)


class Meter:
    def __init__(self):
        self.calls: list[tuple[int, int]] = []
        logger.add(self._sink, level="INFO", format="{message}")

    def _sink(self, message):
        m = USAGE.search(str(message))
        if m:
            self.calls.append((int(m.group(1)), int(m.group(2))))

    @property
    def total(self) -> int:
        return sum(p + c for p, c in self.calls)


def show(label: str, turns: list[dict]) -> None:
    for t in turns:
        text = t["text"]
        print(f"   {label}: [{t['persona']}] {t.get('name')}: {text}")
        print(f"      sentences {len(SENT.split(text))}, words {len(text.split())}, last char U+{ord(text[-1]):04X}, "
              f"tag left: {bool(TAG.search(text))}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cap-en", type=int, default=8000)
    ap.add_argument("--cap-ur", type=int, default=4000)
    args = ap.parse_args()
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SimBase.metadata.create_all(eng)
    db = sessionmaker(bind=eng)()
    user = SimpleNamespace(id="live-check-user", role=UserRole.STUDENT)
    svc = SimulatorService(db, user)
    meter = Meter()
    guess = 1700                                    # the most one hearing call has used so far

    def room(cap: int, start: int) -> bool:
        if meter.total - start + guess > cap:
            print(f"   STOP: the next call could pass the cap of {cap} (used {meter.total - start}).")
            return False
        return True

    print("=== ENGLISH: witness, judge and order (cap %d)" % args.cap_en)
    s0 = meter.total
    s = svc.start_hearing("custody_hamza", "a", "witnesses", "aunt", "standard", "en")
    print("opening (scripted, 0 tokens):", [t["persona"] for t in s["turns"]])
    for q in ("How many times did you visit Hamza last year?", "Who told you the child was neglected?"):
        if not room(args.cap_en, s0):
            break
        before = meter.total
        r = svc.send_turn(s["id"], q)
        print(f"\nUSER: {q}")
        show("AI", r["ai_turns"])
        print(f"   tokens this turn: {meter.total - before}")
    for stage in ("final_arguments",):
        svc.advance_stage(s["id"], stage)
    for q in ("My Lady, Hamza is settled with his mother and his school report shows steady improvement.",):
        if not room(args.cap_en, s0):
            break
        before = meter.total
        r = svc.send_turn(s["id"], q)
        print(f"\nUSER: {q}")
        show("AI", r["ai_turns"])
        print(f"   tokens this turn: {meter.total - before}")
    if room(args.cap_en, s0):
        before = meter.total
        out = svc.advance_stage(s["id"], "order")
        print("\nJUDGE'S ORDER:")
        show("AI", out["turns"])
        print(f"   tokens for the order: {meter.total - before}")
    print(f"\nENGLISH total: {meter.total - s0} tokens in {len(meter.calls)} calls (cap {args.cap_en})")

    print("\n=== URDU with Roman Urdu input (cap %d)" % args.cap_ur)
    u0, n0 = meter.total, len(meter.calls)
    s = svc.start_hearing("khula_ayesha", "a", "my_response", None, "standard", "ur")
    for q in ("My Lord, meri muwakkila khula chahti hai kyunke shohar ne nafaqa nahi diya.",
              "جناب عالی، حق مہر آج تک ادا نہیں ہوا۔"):
        if not room(args.cap_ur, u0):
            break
        before = meter.total
        r = svc.send_turn(s["id"], q)
        print(f"\nUSER: {q}")
        show("AI", r["ai_turns"])
        print(f"   tokens this turn: {meter.total - before}")
    print(f"\nURDU total: {meter.total - u0} tokens in {len(meter.calls) - n0} calls (cap {args.cap_ur})")
    print(f"\nALL: {meter.total} tokens")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
