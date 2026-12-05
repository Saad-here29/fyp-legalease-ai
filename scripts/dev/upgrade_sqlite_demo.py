"""One-off, idempotent fix-up for the local demo SQLite database (backend/.env
DATABASE_URL): adds the two hearing columns from migration
b7d4f1a9e8c3_hearing_time_and_venue (next_hearing_time, hearing_venue) to the
cases table, with ALTER TABLE, only if they are not already there.

Does nothing else: no table is dropped, deleted or recreated. Also prints a
read-only comparison of every SQLAlchemy model's columns against what the
database file actually has (reports differences; never changes them).

Refuses to run against anything but a local SQLite file.

    cd backend
    venv\\Scripts\\python ..\\scripts\\dev\\upgrade_sqlite_demo.py
"""

from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
os.chdir(BACKEND)                      # relative sqlite paths in .env are relative to backend/
sys.path.insert(0, str(BACKEND))

from sqlalchemy.engine import make_url  # noqa: E402

import app.models  # noqa: E402,F401  (registers every table on Base.metadata)
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402

# The two columns added by alembic/versions/b7d4f1a9e8c3_hearing_time_and_venue.py
HEARING_COLUMNS = {
    "next_hearing_time": "TIME",
    "hearing_venue": "VARCHAR(200)",
}


def _db_path() -> Path:
    if not settings.DATABASE_URL.startswith("sqlite"):
        print("DATABASE_URL is not a local SQLite file; refusing to touch it.")
        raise SystemExit(1)
    db_file = make_url(settings.DATABASE_URL).database
    if not db_file or db_file == ":memory:":
        print("DATABASE_URL has no on-disk file; nothing to do.")
        raise SystemExit(1)
    path = Path(db_file).resolve()
    if not path.exists():
        print(f"{path} does not exist; nothing to do.")
        raise SystemExit(1)
    return path


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def model_vs_db_diff(conn: sqlite3.Connection) -> list[str]:
    """Read-only: every table/column the SQLAlchemy models define that the
    database file doesn't have. Changes nothing."""
    diffs = []
    existing_tables = _tables(conn)
    for name, table in Base.metadata.tables.items():
        if name not in existing_tables:
            diffs.append(f"table missing: {name}")
            continue
        db_cols = _columns(conn, name)
        for col in table.columns:
            if col.name not in db_cols:
                diffs.append(f"{name}.{col.name} missing")
    return diffs


def main() -> int:
    path = _db_path()
    print(f"Demo database: {path}")
    conn = sqlite3.connect(path)
    try:
        diffs = model_vs_db_diff(conn)
        if diffs:
            print("Model vs database differences (read-only check):")
            for d in diffs:
                print(f"  - {d}")
        else:
            print("Model vs database: no differences.")

        existing = _columns(conn, "cases")
        added = []
        for col, sql_type in HEARING_COLUMNS.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE cases ADD COLUMN {col} {sql_type}")
                added.append(col)
        conn.commit()
        print(f"Added to cases: {', '.join(added)}" if added
              else "cases already has next_hearing_time and hearing_venue; nothing to add.")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
