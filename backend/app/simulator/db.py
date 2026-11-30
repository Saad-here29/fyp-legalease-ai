"""The simulator's own database: a SQLite file holding the simulator tables
only (sessions and turns). Independent of DATABASE_URL, so the simulator runs
without PostgreSQL. Tables are created on first use (init_db_once) or by
`python -m app.simulator.db`."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class SimBase(DeclarativeBase):
    """Declarative base for the simulator tables (not the app's Base)."""


def _make_engine(url: str):
    u = make_url(url)
    sqlite = u.get_backend_name() == "sqlite"
    if sqlite and u.database and u.database != ":memory:":
        Path(u.database).parent.mkdir(parents=True, exist_ok=True)
    kwargs = {"connect_args": {"check_same_thread": False}} if sqlite else {}
    return create_engine(url, **kwargs)


engine = _make_engine(settings.SIMULATOR_DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

_ready = False


def init_db() -> None:
    from app.simulator import models  # noqa: F401  (registers the tables)
    SimBase.metadata.create_all(bind=engine)


def init_db_once() -> None:
    global _ready
    if not _ready:
        init_db()
        _ready = True


def get_sim_db() -> Generator[Session, None, None]:
    init_db_once()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


if __name__ == "__main__":
    init_db()
    print(f"Simulator tables ready in {engine.url}")
