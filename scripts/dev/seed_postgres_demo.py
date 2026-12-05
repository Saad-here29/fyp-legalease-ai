"""Seed demo users and cases into the database named by backend/.env (PostgreSQL or SQLite).

    cd backend
    set DEMO_PASSWORD=...           (PowerShell: $env:DEMO_PASSWORD = "...")
    venv\Scripts\python ..\scripts\dev\seed_postgres_demo.py

Idempotent: an existing user (by email) or case (by title + lawyer) is left as it is.
The password comes from DEMO_PASSWORD so none is stored in Git. Run `alembic upgrade head` first.

Users (all verified and active):
    demo.lawyer@example.com    lawyer  (owns the demo cases)
    demo.lawyer2@example.com   lawyer  (a second lawyer, for access tests)
    demo.client@example.com    client  (linked to the first two cases)
    demo.student@example.com   student
"""

from __future__ import annotations

import os
import sys
from datetime import date, time, timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

from sqlalchemy import select  # noqa: E402

import app.models  # noqa: E402,F401  (registers every table)
from app.core.security import hash_password  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.case import Case  # noqa: E402
from app.models.client import Client  # noqa: E402
from app.models.enums import CaseType, UserRole  # noqa: E402
from app.models.lawyer import Lawyer  # noqa: E402
from app.models.student import Student  # noqa: E402
from app.models.user import User  # noqa: E402
from app.schemas.cases import CaseCreate  # noqa: E402
from app.services.case_service import CaseService  # noqa: E402
from app.simulator.db import init_db  # noqa: E402

USERS = (
    ("demo.lawyer@example.com", "Demo Lawyer", UserRole.LAWYER),
    ("demo.lawyer2@example.com", "Second Lawyer", UserRole.LAWYER),
    ("demo.client@example.com", "Demo Client", UserRole.CLIENT),
    ("demo.student@example.com", "Demo Student", UserRole.STUDENT),
)
PROFILE = {UserRole.LAWYER: Lawyer, UserRole.CLIENT: Client, UserRole.STUDENT: Student}

CASES = (
    ("Custody of minor Hamza", CaseType.CUSTODY, "demo.client@example.com", 10),
    ("Recovery of dower and maintenance", CaseType.MAINTENANCE, "demo.client@example.com", 24),
    ("Partition of inherited house", CaseType.INHERITANCE, None, None),
    ("Khula petition", CaseType.DIVORCE, None, 40),
)


def main() -> int:
    password = os.environ.get("DEMO_PASSWORD")
    if not password:
        print("Set DEMO_PASSWORD first.")
        return 1
    init_db()                                   # the simulator's own tables
    db = SessionLocal()
    try:
        users = {}
        for email, name, role in USERS:
            u = db.scalar(select(User).where(User.email == email))
            if u is None:
                u = User(email=email, password_hash=hash_password(password), full_name=name, role=role,
                         is_active=True, is_verified=True)
                db.add(u)
                db.flush()
                db.add(PROFILE[role](user_id=u.id))
                print(f"user added: {email} ({role.value})")
            users[email] = u
        db.commit()

        lawyer = users["demo.lawyer@example.com"]
        svc = CaseService(db)
        for title, ctype, client_email, hearing_in in CASES:
            if db.scalar(select(Case).where(Case.title == title, Case.assigned_lawyer_id == lawyer.id)):
                continue
            payload = CaseCreate(
                title=title, case_type=ctype, description=f"Demo case: {title.lower()}.",
                court_code="Family Court Lahore", petitioner="Petitioner", respondent="Respondent",
                client_email=client_email,
                next_hearing_date=date.today() + timedelta(days=hearing_in) if hearing_in else None,
                next_hearing_time=time(10, 30) if hearing_in else None,
                hearing_venue="Court Room 3" if hearing_in else None,
            )
            svc.create(payload, lawyer)
            print(f"case added: {title}")
        print(f"users: {db.query(User).count()}  cases: {db.query(Case).count()}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
