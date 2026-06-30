"""
middleware.py — Production Middleware Stack
============================================

Adds three layers of production hardening to the FastAPI application:

1. SecurityHeadersMiddleware  — injects HTTP security headers on every response
2. RateLimitMiddleware        — per-IP sliding-window rate limiting (in-memory)
3. RequestIDMiddleware        — injects X-Request-ID for distributed tracing

Usage (in main.py):
    from backend.app.core.middleware import add_middleware
    add_middleware(app)
"""

import time
import uuid
import logging
from collections import defaultdict, deque
from typing import Callable

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from backend.app.core.config import settings

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# 1. Security Headers Middleware
# ══════════════════════════════════════════════════════════════════════════════

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """
    Injects production-grade HTTP security headers on every response.

    These headers instruct browsers to enforce additional security controls.
    They are free to add and eliminate entire classes of attacks
    (XSS, clickjacking, MIME sniffing, HSTS stripping).
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)

        # Prevent MIME type sniffing — browser must respect Content-Type
        response.headers["X-Content-Type-Options"] = "nosniff"

        # Clickjacking protection — disallow embedding in iframes
        response.headers["X-Frame-Options"] = "DENY"

        # XSS protection — legacy browsers (Chrome < 78, IE)
        response.headers["X-XSS-Protection"] = "1; mode=block"

        # Referrer policy — don't leak URL parameters to third-party sites
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"

        # Content Security Policy — restrict where scripts/images can load from
        # Keep permissive for API-only service; tighten if serving HTML.
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"

        # Permissions Policy — disable unused browser APIs
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"

        # HSTS — force HTTPS for 1 year in production
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = (
                "max-age=31536000; includeSubDomains; preload"
            )

        # Remove server identification header
        if "server" in response.headers:
            del response.headers["server"]
        if "x-powered-by" in response.headers:
            del response.headers["x-powered-by"]

        return response


# ══════════════════════════════════════════════════════════════════════════════
# 2. Rate Limiting Middleware
# ══════════════════════════════════════════════════════════════════════════════

# Default limits — tunable via environment variables if added to config.py
RATE_LIMIT_REQUESTS = 60      # requests per window
RATE_LIMIT_WINDOW_SECONDS = 60  # sliding window duration


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Sliding-window per-IP rate limiter.

    Allows RATE_LIMIT_REQUESTS requests per RATE_LIMIT_WINDOW_SECONDS per IP.
    Returns HTTP 429 with Retry-After header when exceeded.

    Design notes:
    - Uses an in-memory deque of request timestamps per IP.
    - Suitable for single-process deployments (1–2 uvicorn workers).
    - For multi-process or multi-node, replace with Redis-backed rate limiting
      (e.g., `slowapi` with Redis backend).
    - Health endpoints are excluded to avoid failing orchestrator probes.
    """

    def __init__(self, app: FastAPI):
        super().__init__(app)
        # {ip: deque of timestamps}
        self._request_log: dict[str, deque] = defaultdict(deque)

    def _get_client_ip(self, request: Request) -> str:
        """Extract real client IP, respecting X-Forwarded-For from a trusted proxy."""
        forwarded_for = request.headers.get("X-Forwarded-For")
        if forwarded_for:
            # Take the first (leftmost) address — the actual client
            return forwarded_for.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        # Exempt health/liveness/readiness probes from rate limiting
        if request.url.path in ("/health", "/ready", "/live", "/metrics"):
            return await call_next(request)

        ip = self._get_client_ip(request)
        now = time.monotonic()
        window_start = now - RATE_LIMIT_WINDOW_SECONDS

        # Purge timestamps outside the current window
        queue = self._request_log[ip]
        while queue and queue[0] < window_start:
            queue.popleft()

        if len(queue) >= RATE_LIMIT_REQUESTS:
            retry_after = int(queue[0] + RATE_LIMIT_WINDOW_SECONDS - now) + 1
            logger.warning(
                "Rate limit exceeded. ip=%s requests_in_window=%d retry_after=%ds",
                ip, len(queue), retry_after,
            )
            return JSONResponse(
                status_code=429,
                content={
                    "error": "rate_limit_exceeded",
                    "message": f"Too many requests. Retry after {retry_after} seconds.",
                    "retry_after_seconds": retry_after,
                },
                headers={"Retry-After": str(retry_after)},
            )

        queue.append(now)
        return await call_next(request)


# ══════════════════════════════════════════════════════════════════════════════
# 3. Request ID Middleware
# ══════════════════════════════════════════════════════════════════════════════

class RequestIDMiddleware(BaseHTTPMiddleware):
    """
    Injects a unique X-Request-ID header on every request and response.

    If the caller provides X-Request-ID, it is reused (for tracing across services).
    Otherwise a new UUID4 is generated.

    The request ID is stored in request.state.request_id so handlers can
    include it in log messages for end-to-end tracing.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id

        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


# ══════════════════════════════════════════════════════════════════════════════
# Registration helper
# ══════════════════════════════════════════════════════════════════════════════

def add_middleware(app: FastAPI) -> None:
    """
    Registers all middleware on the FastAPI application.
    Order matters: middleware is applied in reverse registration order (LIFO).

    Execution order on a request:
        RequestID → RateLimit → SecurityHeaders → [route handler]
    """
    # Registered last = outermost wrapper = executed first on request
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    logger.info(
        "Middleware registered: SecurityHeaders, RateLimit (%d req/%ds), RequestID",
        RATE_LIMIT_REQUESTS,
        RATE_LIMIT_WINDOW_SECONDS,
    )
