"""Shared pytest fixtures — DB session override, FastAPI test client, faker."""

import os

from cryptography.fernet import Fernet

# TestClient runs the app lifespan, which would start loading the 539 MB NER
# model for every test client. Off by default; test_ner.py opts back in.
os.environ.setdefault("NER_ENABLED", "false")

# The suite must not depend on whatever FILE_ENCRYPTION_KEY (if any) is set
# in the developer's own .env: forced to a fixed key here, before settings
# are loaded, so uploads are always encrypted in tests regardless of the
# local environment. Individual tests that need the "no key configured"
# case (e.g. tests/security/test_file_encryption.py) monkeypatch it back to
# "" for just that test.
TEST_FILE_ENCRYPTION_KEY = Fernet.generate_key().decode()
os.environ["FILE_ENCRYPTION_KEY"] = TEST_FILE_ENCRYPTION_KEY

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
    its own engine + schema, which is fast for in-memory SQLite.

    TEST_DATABASE_URL (opt-in) runs the same tests on another database, e.g. a
    throwaway PostgreSQL database: its tables are created and dropped per test,
    so never point it at a database holding real data."""
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        eng = create_engine(url)
        Base.metadata.drop_all(bind=eng)          # a previous run that was killed mid-test
    else:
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


@pytest.fixture(autouse=True)
def _reset_search_cache():
    """embed_query's query cache lives in memory for the whole process too —
    clear it so one test's (possibly stale or differently-mocked) cached
    vector is never reused by an unrelated test asking the same question."""
    from app.ai import embeddings
    embeddings._QUERY_CACHE.clear()
    yield
    embeddings._QUERY_CACHE.clear()
