"""Set up the Practice Simulator demo without PostgreSQL.

    cd backend
    venv\Scripts\python ..\scripts\simulator\seed_demo.py

What it does (and nothing else):
  1. Creates the simulator's own SQLite database (simulator tables only):
     backend/storage/simulator/simulator.db.
  2. When DATABASE_URL is a local SQLite file (the demo setting in backend/.env),
     creates the app's tables there and adds two verified demo users, so the
     normal login page works with no PostgreSQL:
         demo.student@example.com   (law student)
         demo.lawyer@example.com    (lawyer)
         password: Demo@12345
It REFUSES to touch a PostgreSQL DATABASE_URL (your real data): with Supabase,
sign in with a real student or lawyer account instead.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)                      # relative sqlite paths in .env are relative to backend/
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

import app.models  # noqa: E402,F401  (registers every table)
from app.core.config import settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.user import User  # noqa: E402
from app.simulator.db import engine as sim_engine  # noqa: E402
from app.simulator.db import init_db  # noqa: E402

PASSWORD = "Demo@12345"
DEMO_USERS = (
    ("demo.student@example.com", "Demo Student", UserRole.STUDENT),
    ("demo.lawyer@example.com", "Demo Lawyer", UserRole.LAWYER),
)


def main() -> int:
    init_db()
    print(f"Simulator database ready: {sim_engine.url}")

    if not settings.DATABASE_URL.startswith("sqlite"):
        print("DATABASE_URL is not a local SQLite file, so no demo users were added.\n"
              "Sign in with a real student or lawyer account (the simulator tables are ready).")
        return 0

    from sqlalchemy.engine import make_url
    db_file = make_url(settings.DATABASE_URL).database
    if db_file and db_file != ":memory:":
        Path(db_file).parent.mkdir(parents=True, exist_ok=True)       # the app does not create the folder
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        for email, name, role in DEMO_USERS:
            if db.scalar(select(User).where(User.email == email)):
                print(f"Demo user exists: {email}")
                continue
            db.add(User(email=email, password_hash=hash_password(PASSWORD), full_name=name, role=role,
                        is_active=True, is_verified=True))
            print(f"Demo user created: {email} ({role.value})")
        db.commit()
    print(f"Main (demo) database: {engine.url}\nPassword for both demo users: {PASSWORD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
