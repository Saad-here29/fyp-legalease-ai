"""Rate limits: login (by IP), AI routes and uploads (by user), 429 + Retry-After."""

import pytest

from app.core import rate_limit
from app.core.config import settings
from app.core.rate_limit import SlidingWindowLimiter, parse_rule


def test_parse_rule():
    assert parse_rule("10/60") == (10, 60)
    assert parse_rule("5") == (5, 60)


def test_window_allows_then_blocks_then_frees():
    lim = SlidingWindowLimiter()
    for i in range(3):
        assert lim.check("k", 3, 60, now=100.0 + i) == 0
    wait = lim.check("k", 3, 60, now=103.0)
    assert wait == pytest.approx(57.0)        # oldest hit (100) leaves the window at 160
    assert lim.check("k", 3, 60, now=160.5) == 0


def test_keys_are_separate():
    lim = SlidingWindowLimiter()
    assert lim.check("a", 1, 60, now=1) == 0
    assert lim.check("a", 1, 60, now=2) > 0
    assert lim.check("b", 1, 60, now=2) == 0


def test_login_limited_by_ip_with_retry_after(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN", "3/60")
    body = {"email": "nobody@example.com", "password": "WrongPass123"}
    codes = [client.post("/api/v1/auth/login", json=body).status_code for _ in range(3)]
    assert 429 not in codes
    r = client.post("/api/v1/auth/login", json=body)
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
    assert 1 <= int(r.headers["Retry-After"]) <= 60


def test_login_aliases_share_one_bucket(client, monkeypatch):
    """Sign-up, OTP and reset routes count against the same per-IP budget,
    so switching route does not get a fresh allowance."""
    monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN", "2/60")
    client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": "x" * 8})
    client.post("/api/v1/auth/forgot-password", json={"email": "a@example.com"})
    r = client.post("/api/v1/auth/resend-otp", json={"email": "a@example.com"})
    assert r.status_code == 429


def test_disabled_switch(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN", "1/60")
    body = {"email": "nobody@example.com", "password": "WrongPass123"}
    codes = [client.post("/api/v1/auth/login", json=body).status_code for _ in range(3)]
    assert 429 not in codes


def test_forwarded_for_header_is_not_trusted(client, monkeypatch):
    """A client cannot dodge the IP limit by sending a new X-Forwarded-For each time."""
    monkeypatch.setattr(settings, "RATE_LIMIT_LOGIN", "1/60")
    body = {"email": "nobody@example.com", "password": "WrongPass123"}
    client.post("/api/v1/auth/login", json=body, headers={"X-Forwarded-For": "1.1.1.1"})
    r = client.post("/api/v1/auth/login", json=body, headers={"X-Forwarded-For": "2.2.2.2"})
    assert r.status_code == 429


def test_signed_in_user_keyed_by_user_not_ip(monkeypatch):
    from starlette.requests import Request

    from app.core.security import create_access_token

    token = create_access_token("11111111-1111-1111-1111-111111111111", "lawyer")
    scope = {"type": "http", "headers": [(b"authorization", f"Bearer {token}".encode())],
             "client": ("9.9.9.9", 1)}
    assert rate_limit.client_key(Request(scope)) == "user:11111111-1111-1111-1111-111111111111"
    anon = {"type": "http", "headers": [], "client": ("9.9.9.9", 1)}
    assert rate_limit.client_key(Request(anon)) == "ip:9.9.9.9"
    bad = {"type": "http", "headers": [(b"authorization", b"Bearer not-a-token")], "client": ("9.9.9.9", 1)}
    assert rate_limit.client_key(Request(bad)) == "ip:9.9.9.9"


def test_ai_route_limited_before_model_call(client, monkeypatch):
    """The limit runs before authentication and before any model call, so a
    flood of AI requests never reaches Groq."""
    monkeypatch.setattr(settings, "RATE_LIMIT_AI", "2/60")
    codes = [client.post("/api/v1/chat/message", json={"message": "hi"}).status_code for _ in range(3)]
    assert codes[:2] == [401, 401]          # not signed in: counted by IP, refused by auth
    assert codes[2] == 429


def test_upload_route_limited(client, monkeypatch):
    monkeypatch.setattr(settings, "RATE_LIMIT_UPLOAD", "1/60")
    files = {"file": ("a.txt", b"hello", "text/plain")}
    client.post("/api/v1/documents/upload", files=files)
    r = client.post("/api/v1/documents/upload", files=files)
    assert r.status_code == 429
