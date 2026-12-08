"""Security response headers on every response: X-Content-Type-Options,
X-Frame-Options, Referrer-Policy and a restrictive Content-Security-Policy
for the API. Strict-Transport-Security is added only outside development,
since a local HTTP demo would otherwise get stuck telling the browser to
only ever use HTTPS for this host."""

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import settings

# The interactive docs page loads Swagger UI's JS/CSS from a CDN; a
# restrictive CSP there would just break the page, so it's left off these.
_DOCS_PATHS = {"/docs", "/redoc", "/openapi.json"}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds security headers to every response, skipping CSP on the docs paths."""

    async def dispatch(self, request: Request, call_next) -> Response:
        """Call through to the handler, then attach the security headers to its response."""
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path not in _DOCS_PATHS:
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if not settings.is_development:
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response
