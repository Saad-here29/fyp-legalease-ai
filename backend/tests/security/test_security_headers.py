"""Security response headers on every response (app/middlewares/security_headers.py)."""

from app.core.config import settings


def test_every_response_gets_the_basic_headers(client):
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"


def test_docs_page_has_no_csp_so_swagger_ui_still_loads(client):
    r = client.get("/docs")
    assert "content-security-policy" not in r.headers


def test_hsts_only_outside_development(client, monkeypatch):
    r = client.get("/health")
    assert "strict-transport-security" not in r.headers

    monkeypatch.setattr(settings, "APP_ENV", "production")
    r = client.get("/health")
    assert r.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"
