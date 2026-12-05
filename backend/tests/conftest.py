"""Shared pytest fixtures — DB session override, FastAPI test client, faker."""

import os

# TestClient runs the app lifespan, which would start loading the 539 MB NER
# model for every test client. Off by default; test_ner.py opts back in.
os.environ.setdefault("NER_ENABLED", "false")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.db.base import Base  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture
def engine():
    """Fresh in-memory SQLite engine per test — service code calls commit(),
    so we cannot rely on per-test rollback to isolate state. Each test gets
    its own engine + schema, which is fast for in-memory SQLite."""
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=eng)
    yield eng
    Base.metadata.drop_all(bind=eng)
    eng.dispose()


@pytest.fixture
def db_session(engine):
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db_session):
    def _override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """Rate-limit counters live in memory for the whole process; each test
    starts with empty counters so one test's requests don't limit the next."""
    from app.core.rate_limit import limiter
    limiter.reset()
    yield
    limiter.reset()
