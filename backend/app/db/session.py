"""
session.py — Database infrastructure layer.

Responsibilities:
  - Owns the SQLAlchemy engine singleton (connection pool).
  - Provides the ORM declarative Base for model definitions.
  - Exposes get_db(), the FastAPI dependency-injection generator.

Design decisions:
  - Engine is created lazily via get_engine() + @lru_cache so the module
    can be imported in unit tests without attempting a real MySQL connection.
  - Tests can swap the engine by calling get_engine.cache_clear() then
    monkeypatching get_engine to return a test engine.
"""

import logging
from functools import lru_cache
from typing import Generator

from sqlalchemy import create_engine, Engine
from sqlalchemy.orm import declarative_base, sessionmaker, Session

from backend.app.core.config import settings

logger = logging.getLogger(__name__)

# Declarative base shared by all ORM model definitions in models.py.
Base = declarative_base()


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """
    Creates and returns the SQLAlchemy engine singleton.

    Using @lru_cache(maxsize=1) means:
      - The engine is built exactly once per process lifetime.
      - Tests can call get_engine.cache_clear() to reset and inject
        a test engine without touching module-level globals.

    Pool parameters are sourced from settings so they are tunable
    per deployment tier via environment variables.
    """
    engine = create_engine(
        settings.DATABASE_URL,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_recycle=settings.DB_POOL_RECYCLE,
        pool_timeout=settings.DB_POOL_TIMEOUT,   # fail fast under load (default 10s)
        pool_pre_ping=True,                       # discard stale connections silently
        # echo SQL statements only in DEBUG mode — never in production
        # (production echo=True would log full queries, including sensitive filter values)
        echo=settings.LOG_LEVEL == "DEBUG",
        echo_pool=False,
        connect_args={
            # Explicit charset prevents Unicode corruption on MySQL servers
            # that default to latin1 on older versions.
            "charset": "utf8mb4",
        },
    )

    logger.info(
        "SQLAlchemy engine created. pool_size=%d max_overflow=%d "
        "pool_recycle=%ds pool_timeout=%ds",
        settings.DB_POOL_SIZE,
        settings.DB_MAX_OVERFLOW,
        settings.DB_POOL_RECYCLE,
        settings.DB_POOL_TIMEOUT,
    )
    return engine


def _make_session_factory() -> sessionmaker:
    """
    Builds the SessionLocal factory bound to the (lazy) engine.
    Called once at module load — the factory itself does not open
    any connections; individual sessions are created on demand.
    """
    return sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=get_engine(),
    )


# Session factory — call SessionLocal() to obtain a new Session object.
SessionLocal = _make_session_factory()


def get_db() -> Generator[Session, None, None]:
    """
    FastAPI dependency-injection generator.

    Yields one SQLAlchemy Session per HTTP request and guarantees
    the session is closed in the finally block regardless of whether
    the request handler raised an exception.

    Usage in endpoint:
        @router.post("/query")
        def my_endpoint(db: Session = Depends(get_db)):
            ...
    """
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
