"""
main.py — FastAPI Application Entry Point
==========================================

Responsibilities:
  - Bootstrap the FastAPI app with title, version, and OpenAPI metadata.
  - Register production middleware (security headers, rate limiting, CORS).
  - Expose /health, /ready, and /live probe endpoints.
  - Verify database connectivity on startup.
  - Include the v1 API router.
"""

import logging
import time
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from backend.app.core.config import settings
from backend.app.core.middleware import add_middleware
from backend.app.api.v1.api import api_router
from backend.app.db.session import get_engine

# ── Logging setup ──────────────────────────────────────────────────────────────
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL, logging.INFO),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("backend.app.main")

# ── Application startup timestamp (for uptime reporting) ──────────────────────
_START_TIME: float = time.monotonic()

# ── FastAPI application ────────────────────────────────────────────────────────
app = FastAPI(
    title=settings.PROJECT_NAME,
    description=(
        "AI-powered natural language interface for school fee management. "
        "Translates plain English questions into safe, validated MySQL queries "
        "and returns human-readable summaries with structured data."
    ),
    version="1.0.0",
    contact={
        "name": "School Assistant Team",
        "email": "support@schoolassistant.ai",
    },
    license_info={
        "name": "MIT",
    },
    # Disable docs in production to reduce attack surface
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
)

# ── CORS configuration ─────────────────────────────────────────────────────────
# Production: restrict to the Streamlit frontend origin only.
# Development: allow all origins for local testing convenience.
_ALLOWED_ORIGINS = (
    ["http://localhost:8501", "http://127.0.0.1:8501"]
    if not settings.is_production
    else ["http://frontend:8501"]   # Docker service name in production
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["POST", "GET"],
    allow_headers=["Content-Type", "X-API-Key", "X-Request-ID"],
)

# ── Custom middleware (security headers, rate limiting, request ID) ────────────
add_middleware(app)

# ── Startup event ──────────────────────────────────────────────────────────────
@app.on_event("startup")
def verify_db_connectivity():
    """Checks database availability at application start."""
    try:
        connection = get_engine().connect()
        connection.close()
        logger.info(
            "Database connectivity verified on startup. "
            "host=%s db=%s",
            settings.MYSQL_HOST,
            settings.MYSQL_DATABASE,
        )
    except Exception as e:
        # Log critical but do NOT exit — the readiness probe will reflect
        # the unhealthy state, allowing orchestrators to route traffic away
        # while the app keeps attempting to reconnect.
        logger.critical(
            "CRITICAL: Failed to connect to MySQL on startup. "
            "The /ready endpoint will return 503 until the database is reachable. "
            "error=%s", e
        )


# ── Register API v1 routes ─────────────────────────────────────────────────────
app.include_router(api_router, prefix="/api/v1")


# ══════════════════════════════════════════════════════════════════════════════
# HEALTH PROBES
# Three separate endpoints per Kubernetes / Docker Compose convention:
#
#   /health   — combined status for human operators and dashboards
#   /live     — liveness probe: "is the process alive?" (restart if returns 500)
#   /ready    — readiness probe: "can this instance serve traffic?" (remove from
#               load balancer if returns 503, but don't restart)
# ══════════════════════════════════════════════════════════════════════════════

@app.get("/health", tags=["system"], summary="Combined health status")
def health_check() -> dict:
    """
    Returns combined health status including database connectivity.
    For orchestrators: use /live and /ready instead of this endpoint.
    """
    db_ok = False
    db_error = None
    try:
        conn = get_engine().connect()
        conn.close()
        db_ok = True
    except Exception as e:
        db_error = str(e)

    uptime_seconds = round(time.monotonic() - _START_TIME, 1)

    return {
        "status": "healthy" if db_ok else "degraded",
        "database": "connected" if db_ok else "disconnected",
        "database_error": db_error,
        "service": settings.PROJECT_NAME,
        "environment": settings.ENVIRONMENT,
        "version": "1.0.0",
        "uptime_seconds": uptime_seconds,
    }


@app.get("/live", tags=["system"], summary="Liveness probe")
def liveness_probe() -> dict:
    """
    Liveness probe — returns 200 if the process is alive.

    This endpoint intentionally does NOT check external dependencies (DB, LLM).
    Kubernetes restarts the container only if this returns non-200 or times out.
    A DB failure should NOT restart the process — it should just remove it from
    the load balancer via the readiness probe.
    """
    return {"status": "alive", "uptime_seconds": round(time.monotonic() - _START_TIME, 1)}


@app.get("/ready", tags=["system"], summary="Readiness probe")
def readiness_probe() -> dict:
    """
    Readiness probe — returns 200 only if the service is ready to handle traffic.

    Checks database connectivity. Returns 503 if the database is unreachable,
    signalling the load balancer to stop sending requests to this instance.
    """
    from fastapi import Response
    from fastapi.responses import JSONResponse

    try:
        conn = get_engine().connect()
        conn.close()
        return {"status": "ready", "database": "connected"}
    except Exception as e:
        logger.warning("Readiness probe failed: database unreachable. error=%s", e)
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "database": "disconnected",
                "error": str(e),
            },
        )
