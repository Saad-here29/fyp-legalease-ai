"""The simulator's own database: a SQLite file holding the simulator tables
only (sessions and turns). Independent of DATABASE_URL, so the simulator runs
without PostgreSQL. Tables are created on first use (init_db_once) or by
`python -m app.simulator.db`."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import Boolean, create_engine, inspect, text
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


def _add_missing_columns() -> None:
    """create_all makes new tables but never changes an existing one, so a database made by an
    earlier version would lack a column added later. Add any missing column (nullable, or with a
    simple default) so an existing simulator.db keeps working. Nothing is dropped or rewritten."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in SimBase.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = f"ALTER TABLE {table.name} ADD COLUMN {col.name} {col.type.compile(engine.dialect)}"
                if not col.nullable:
                    default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                    if default is None:
                        continue                     # cannot add a required column without a default
                    value = int(default) if isinstance(col.type, Boolean) else repr(default)
                    ddl += f" NOT NULL DEFAULT {value}"
                conn.execute(text(ddl))


def init_db() -> None:
    """Create any missing simulator tables and add any columns missing from an older database."""
    from app.simulator import models  # noqa: F401  (registers the tables)
    SimBase.metadata.create_all(bind=engine)
    _add_missing_columns()


def init_db_once() -> None:
    """Runs init_db() on first call only; later calls are a no-op for the life of the process."""
    global _ready
    if not _ready:
        init_db()
        _ready = True


def get_sim_db() -> Generator[Session, None, None]:
    """FastAPI dependency: yields a simulator-DB session, initialising the tables if needed."""
    init_db_once()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


if __name__ == "__main__":
    init_db()
    print(f"Simulator tables ready in {engine.url}")
