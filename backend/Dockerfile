# syntax=docker/dockerfile:1
FROM python:3.11-slim AS base

# ── Security: run as non-root user ────────────────────────────────────────────
RUN groupadd --gid 1001 appgroup && \
    useradd  --uid 1001 --gid appgroup --shell /bin/sh --create-home appuser

WORKDIR /workspace

# ── System dependencies (build-essential only needed at build time) ────────────
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

# ── Python dependencies (cached layer — only rebuilt when requirements change) ─
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# ── Application source (copied last to maximise cache reuse) ──────────────────
COPY backend/ ./backend/

# ── Runtime environment ────────────────────────────────────────────────────────
ENV PYTHONPATH=/workspace \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

EXPOSE 8000

# ── Drop to non-root before starting ──────────────────────────────────────────
USER appuser

# ── Docker health check — used by Compose / Kubernetes liveness probes ────────
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "backend.app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "2", \
     "--log-level", "info", \
     "--access-log"]
