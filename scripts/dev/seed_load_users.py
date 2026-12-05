"""Part D: seed many lawyer accounts + cases + documents + notifications for the Locust load test,
and write a pre-made access token per account (so Locust skips login — only the dedicated login-limit
check in the Locust file actually calls /auth/login). Nothing here calls the AI client.

    cd backend
    set DATABASE_URL=...   (point at the throwaway load-test database, never the real one)
    venv\Scripts\python ..\scripts\dev\seed_load_users.py 300

Writes tests/load/tokens.json: [{"email", "token", "case_id"}, ...]. That file holds no passwords,
but is still local test fixture data — not meant to be committed.
"""

from __future__ import annotations

import json
import os
import sys
import uuid as uuidlib
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("NER_ENABLED", "false")

from app.core.security import create_access_token, hash_password  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.case import Case  # noqa: E402
from app.models.document import Document  # noqa: E402
from app.models.enums import CaseStatus, CaseType, DocumentType, FileType, UserRole  # noqa: E402
from app.models.lawyer import Lawyer  # noqa: E402
from app.models.notification import Notification  # noqa: E402
from app.models.user import User  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "backend" / "tests" / "load" / "tokens.json"


def main() -> int:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    db = SessionLocal()
    rows = []
    try:
        for i in range(n):
            email = f"load.lawyer.{i}@gmail.com"
            u = db.query(User).filter(User.email == email).one_or_none()
            if u is None:
                u = User(email=email, password_hash=hash_password("not-used"), full_name=f"Load Lawyer {i}",
                         role=UserRole.LAWYER, is_active=True, is_verified=True)
                db.add(u)
                db.flush()
                db.add(Lawyer(user_id=u.id))
                case = Case(title=f"Load test case {i}", case_type=CaseType.CIVIL, status=CaseStatus.ASSIGNED,
                           assigned_lawyer_id=u.id, court_code="Civil Court", description="Seeded for load testing.")
                db.add(case)
                db.flush()
                db.add(Document(case_id=case.id, uploaded_by_id=u.id, file_name="note.txt",
                                storage_path=f"/tmp/load/{uuidlib.uuid4()}.txt", sha256_hash=uuidlib.uuid4().hex,
                                file_type=FileType.TXT, file_size_bytes=42, document_type=DocumentType.OTHER,
                                extracted_text="A short note about the hearing."))
                db.add(Notification(user_id=u.id, kind="case_update", title="Case created",
                                    body="Your case was created.", case_id=case.id))
                db.commit()
            else:
                case = db.query(Case).filter(Case.assigned_lawyer_id == u.id).first()
            token = create_access_token(u.id, u.role.value, u.token_version)
            rows.append({"email": email, "token": token, "case_id": str(case.id) if case else None})
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(rows, indent=2))
        print(f"{len(rows)} load-test accounts ready; tokens written to {OUT}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
