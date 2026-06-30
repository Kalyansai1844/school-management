"""
chat_service.py — Request Orchestrator.

Single Responsibility:
  Coordinate the complete user query → SQL → result → summary pipeline.

Owns:
  - Intent classification (BusinessDomain routing)
  - Schema selection (calls schema_loader with domain hint)
  - Prompt building (calls prompts builders with pruned schema)
  - LLM calls (delegates to llm_agent)
  - Validation (delegates to sql_validator)
  - Execution (delegates to db_service)
  - Formatting and summary (delegates to response_formatter + llm_agent)
  - Result cache (bounded, TTL-based, in-process)
  - Conversation history (per session_id, last 3 turns)

Does NOT own:
  - Prompt text (→ prompts.py)
  - Schema reflection (→ schema_loader.py)
  - OpenAI API calls (→ llm_agent.py)
  - SQL AST validation (→ sql_validator.py)
  - DB query execution (→ db_service.py)

Architecture alignment:
  - llm_design.md §1: deterministic 7-step pipeline.
  - llm_design.md §4: intent → domain → table hint → schema_loader.
  - llm_design.md §8: conversation memory (last 3 summaries per session).
  - architecture.md §3: request/response sequence diagram.
"""

import logging
import time
from collections import OrderedDict
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from backend.app.core.exceptions import (
    DatabaseExecutionError,
    LLMGenerationError,
    SQLValidationError,
)
from backend.app.services.db_service import DatabaseService
from backend.app.services.llm_agent import LLMAgent
from backend.app.services.prompts import (
    PROMPT_VERSION,
    build_correction_messages,
    build_sql_messages,
    build_summary_messages,
)
from backend.app.services.response_formatter import ResponseFormatter
from backend.app.services.schema_loader import get_pruned_schema
from backend.app.services.sql_validator import validate_sql

logger = logging.getLogger(__name__)


# ══════════════════════════════════════════════════════════════════════════════
# INTENT CLASSIFICATION
# Owned by chat_service.py — the orchestrator decides routing.
# prompts.py builds prompts; it does not decide which domain a query belongs to.
# ══════════════════════════════════════════════════════════════════════════════

class BusinessDomain(str, Enum):
    """
    Canonical business domains for the school fee management system.

    Each domain maps to a curated set of primary tables. schema_loader
    expands these with FK dependencies to ensure complete join paths.

    When the database schema changes, update DOMAIN_TABLE_MAP here —
    no prompt text modifications required.
    """
    FEES_AND_PAYMENTS = "fees_and_payments"
    OUTSTANDING_FEES  = "outstanding_fees"
    FEE_STRUCTURE     = "fee_structure"
    COLLECTION_REPORT = "collection_report"
    STUDENT_INFO      = "student_info"
    ADMISSIONS        = "admissions"
    VACANCIES         = "vacancies"
    ENQUIRIES         = "enquiries"
    PARENTS           = "parents"
    CLASSES_SECTIONS  = "classes_sections"
    SCHOOL_BRANCH     = "school_branch"
    USERS_ROLES       = "users_roles"
    GENERAL           = "general"  # fallback — full schema


# Primary tables per domain.
# schema_loader.get_pruned_schema(hint_tables=...) expands these with FK deps.
_DOMAIN_TABLE_MAP: Dict[BusinessDomain, List[str]] = {
    BusinessDomain.FEES_AND_PAYMENTS: ["student_fees", "fee_receipts", "students"],
    BusinessDomain.OUTSTANDING_FEES:  ["student_fees", "students"],
    BusinessDomain.FEE_STRUCTURE:     ["fee_structures", "fee_heads", "classes", "academic_years"],
    BusinessDomain.COLLECTION_REPORT: ["fee_receipts", "master_schools"],
    BusinessDomain.STUDENT_INFO:      ["students", "student_enrollments"],
    BusinessDomain.ADMISSIONS:        ["admissions", "admission_documents"],
    BusinessDomain.VACANCIES:         ["classes", "student_enrollments"],
    BusinessDomain.ENQUIRIES:         ["enquiries"],
    BusinessDomain.PARENTS:           ["parents", "student_parents"],
    BusinessDomain.CLASSES_SECTIONS:  ["classes", "sections"],
    BusinessDomain.SCHOOL_BRANCH:     ["master_schools", "branches"],
    BusinessDomain.USERS_ROLES:       ["users", "roles", "permissions", "role_permissions"],
    BusinessDomain.GENERAL:           [],  # empty → full schema returned by schema_loader
}

# Signal phrases: each phrase votes for one domain.
# Votes are aggregated; highest score wins. Ties → GENERAL (safe fallback).
_INTENT_SIGNALS: List[Tuple[str, BusinessDomain]] = [
    # Outstanding / overdue
    ("outstanding",    BusinessDomain.OUTSTANDING_FEES),
    ("overdue",        BusinessDomain.OUTSTANDING_FEES),
    ("unpaid",         BusinessDomain.OUTSTANDING_FEES),
    ("balance",        BusinessDomain.OUTSTANDING_FEES),
    ("delinquent",     BusinessDomain.OUTSTANDING_FEES),
    ("haven't paid",   BusinessDomain.OUTSTANDING_FEES),
    ("not paid",       BusinessDomain.OUTSTANDING_FEES),
    ("3 month",        BusinessDomain.OUTSTANDING_FEES),
    ("three month",    BusinessDomain.OUTSTANDING_FEES),
    # Collection & receipts
    ("collection",     BusinessDomain.COLLECTION_REPORT),
    ("collected",      BusinessDomain.COLLECTION_REPORT),
    ("receipt",        BusinessDomain.COLLECTION_REPORT),
    ("monthly report", BusinessDomain.COLLECTION_REPORT),
    ("revenue",        BusinessDomain.COLLECTION_REPORT),
    ("top paying",     BusinessDomain.COLLECTION_REPORT),
    ("highest paying", BusinessDomain.COLLECTION_REPORT),
    # Fee structure / pricing
    ("fee structure",  BusinessDomain.FEE_STRUCTURE),
    ("fee head",       BusinessDomain.FEE_STRUCTURE),
    ("tuition",        BusinessDomain.FEE_STRUCTURE),
    ("pricing",        BusinessDomain.FEE_STRUCTURE),
    ("frequency",      BusinessDomain.FEE_STRUCTURE),
    ("compare fee",    BusinessDomain.FEE_STRUCTURE),
    # General fees & payments
    ("paid",           BusinessDomain.FEES_AND_PAYMENTS),
    ("payment",        BusinessDomain.FEES_AND_PAYMENTS),
    ("due",            BusinessDomain.FEES_AND_PAYMENTS),
    ("fee",            BusinessDomain.FEES_AND_PAYMENTS),
    # Admissions
    ("admission",          BusinessDomain.ADMISSIONS),
    ("pending admission",  BusinessDomain.ADMISSIONS),
    ("applicant",          BusinessDomain.ADMISSIONS),
    ("document",           BusinessDomain.ADMISSIONS),
    # Vacancies / seats
    ("vacanc",    BusinessDomain.VACANCIES),   # prefix: vacancy, vacancies
    ("seat",      BusinessDomain.VACANCIES),
    ("available", BusinessDomain.VACANCIES),
    ("enroll",    BusinessDomain.VACANCIES),
    # Enquiries / leads
    ("enquir",      BusinessDomain.ENQUIRIES),  # prefix: enquiry, enquiries
    ("lead",        BusinessDomain.ENQUIRIES),
    ("interested",  BusinessDomain.ENQUIRIES),
    ("follow up",   BusinessDomain.ENQUIRIES),
    # Parents
    ("parent",   BusinessDomain.PARENTS),
    ("father",   BusinessDomain.PARENTS),
    ("mother",   BusinessDomain.PARENTS),
    ("guardian", BusinessDomain.PARENTS),
    # Students
    ("student", BusinessDomain.STUDENT_INFO),
    # Classes & sections
    ("class",   BusinessDomain.CLASSES_SECTIONS),
    ("section", BusinessDomain.CLASSES_SECTIONS),
    # School / branch
    ("school", BusinessDomain.SCHOOL_BRANCH),
    ("branch", BusinessDomain.SCHOOL_BRANCH),
    ("campus", BusinessDomain.SCHOOL_BRANCH),
    # Users / roles
    ("user",       BusinessDomain.USERS_ROLES),
    ("role",       BusinessDomain.USERS_ROLES),
    ("permission", BusinessDomain.USERS_ROLES),
    ("login",      BusinessDomain.USERS_ROLES),
]


def classify_intent(user_query: str) -> BusinessDomain:
    """
    Maps a natural language query to a BusinessDomain via signal phrase voting.

    Algorithm:
      1. Lowercase the user query.
      2. For each signal phrase, check substring presence.
      3. Tally votes per domain.
      4. Return the domain with the most votes.
      5. On tie or zero votes → GENERAL (full schema, safe fallback).

    Args:
        user_query: Raw natural language question from the user.

    Returns:
        BusinessDomain enum value.
    """
    query_lower = user_query.lower()
    votes: Dict[BusinessDomain, int] = {}

    for phrase, domain in _INTENT_SIGNALS:
        if phrase in query_lower:
            votes[domain] = votes.get(domain, 0) + 1

    if not votes:
        return BusinessDomain.GENERAL

    max_votes = max(votes.values())
    winners = [d for d, v in votes.items() if v == max_votes]

    if len(winners) == 1:
        return winners[0]

    # Tiebreaker: prefer specific domains over GENERAL
    non_general = [d for d in winners if d != BusinessDomain.GENERAL]
    return non_general[0] if non_general else BusinessDomain.GENERAL


# ══════════════════════════════════════════════════════════════════════════════
# RESULT CACHE (bounded, TTL-based, in-process)
# ══════════════════════════════════════════════════════════════════════════════

class _BoundedTTLCache:
    """
    Thread-unsafe* in-process LRU cache with TTL expiry.

    *FastAPI runs async handlers in a single thread per worker by default.
     For true thread safety in multi-threaded deployments, replace with
     Redis or add threading.Lock.

    Bounded by max_size to prevent unbounded memory growth on long-running
    workers (issue with the original class-level dict).

    Production note: In a multi-worker (Gunicorn) deployment, each worker
    has its own in-process cache. For cross-worker caching, replace this
    with a Redis client. The interface (get/set/evict) is stable.
    """

    def __init__(self, max_size: int = 500, ttl_seconds: int = 300) -> None:
        self._store: OrderedDict[str, Tuple[Any, float]] = OrderedDict()
        self._max_size = max_size
        self._ttl = ttl_seconds

    def get(self, key: str) -> Optional[Any]:
        if key not in self._store:
            return None
        value, ts = self._store[key]
        if time.monotonic() - ts > self._ttl:
            del self._store[key]
            return None
        # LRU: move to end on access
        self._store.move_to_end(key)
        return value

    def set(self, key: str, value: Any) -> None:
        if key in self._store:
            self._store.move_to_end(key)
        self._store[key] = (value, time.monotonic())
        if len(self._store) > self._max_size:
            # Evict oldest entry (front of OrderedDict)
            self._store.popitem(last=False)


# ══════════════════════════════════════════════════════════════════════════════
# CONVERSATION MEMORY (per session_id, last 3 turns)
# ══════════════════════════════════════════════════════════════════════════════

# session_id → list of {"role": "user"|"assistant", "content": str}
# Stores last 3 user questions and their natural-language summaries.
# Raw SQL and result rows are intentionally excluded (llm_design.md §8).
_session_history: Dict[str, List[Dict[str, str]]] = {}
_MAX_HISTORY_TURNS = 3  # 3 turns = 6 messages (user + assistant each)


def _get_history(session_id: Optional[str]) -> List[Dict[str, str]]:
    if not session_id:
        return []
    return _session_history.get(session_id, [])


def _update_history(
    session_id: Optional[str], user_query: str, summary: str
) -> None:
    """Appends a turn to session history. Trims to last MAX_HISTORY_TURNS."""
    if not session_id:
        return
    history = _session_history.setdefault(session_id, [])
    history.append({"role": "user", "content": user_query})
    history.append({"role": "assistant", "content": summary})
    # Keep only the last N complete turns (N user + N assistant messages)
    _session_history[session_id] = history[-(2 * _MAX_HISTORY_TURNS):]


# ══════════════════════════════════════════════════════════════════════════════
# CHAT SERVICE
# ══════════════════════════════════════════════════════════════════════════════

_result_cache = _BoundedTTLCache(max_size=500, ttl_seconds=300)


class ChatService:
    """
    Orchestrates the complete NL → SQL → result → summary pipeline.

    Pipeline (per llm_design.md §1):
      1. Cache check (return immediately on hit)
      2. Intent classification → BusinessDomain
      3. Schema pruning (domain hint → schema_loader)
      4. Prompt building (pruned schema + history → prompts)
      5. SQL generation (LLM)
      6. SQL validation (AST + keyword safety)
      7. DB execution
      8. Self-healing correction loop (up to 1 retry)
      9. Result summarization (LLM)
      10. Cache storage + history update
    """

    def __init__(self) -> None:
        self.llm_agent = LLMAgent()

    def process_user_query(
        self,
        query: str,
        db_session: Any,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Executes the full query pipeline and returns a structured response.

        Args:
            query: Raw natural language question from the user.
            db_session: SQLAlchemy Session from FastAPI Depends(get_db).
            session_id: Optional session identifier for conversation memory.
                        If None, no history is injected or stored.

        Returns:
            Dict with keys: query, generated_sql, columns, rows,
                            summary, domain, execution_time_ms.
        """
        start_time = time.monotonic()
        logger.info("Query received. session_id=%s query=%r", session_id, query)

        # ── Step 1: Cache check ───────────────────────────────────────────────
        cache_key = query.strip().lower()
        cached = _result_cache.get(cache_key)
        if cached is not None:
            logger.info("Cache hit. session_id=%s query=%r", session_id, query)
            # Bug Fix 5: The cached value does NOT include execution_time_ms.
            # We reconstruct the timing here so cache hits report their own
            # (near-zero) latency rather than the original request's DB latency.
            result = dict(cached)
            result["execution_time_ms"] = round(
                (time.monotonic() - start_time) * 1000, 2
            )
            return result

        # ── Step 2: Intent classification ─────────────────────────────────────
        domain = classify_intent(query)
        hint_tables = _DOMAIN_TABLE_MAP.get(domain, [])
        logger.info(
            "Intent classified. domain=%s hint_tables=%s prompt_version=%s",
            domain.value,
            hint_tables,
            PROMPT_VERSION,
        )

        # ── Step 3: Schema pruning ────────────────────────────────────────────
        # Pass domain hint to schema_loader — avoids running keyword scan twice.
        pruned_schema = get_pruned_schema(query, hint_tables=hint_tables or None)

        # ── Step 4: Prompt building ───────────────────────────────────────────
        conversation_history = _get_history(session_id)
        sql_messages = build_sql_messages(query, pruned_schema, conversation_history)

        # ── Step 5: SQL generation ────────────────────────────────────────────
        generated_sql = self.llm_agent.generate_sql(sql_messages)

        # ── Step 6+: SQL validation + execution + self-healing ───────────────
        # Self-healing triggers on BOTH validation failures (bad table/column
        # from hallucination) AND execution failures (runtime DB errors).
        # The LLM gets exactly one correction attempt before we raise to the caller.
        columns: List[str] = []
        rows: List[Any] = []
        executed_sql = generated_sql

        def _validate_and_execute(sql_candidate: str) -> tuple:
            """Validate then execute; returns (validated_sql, columns, rows)."""
            vsql = validate_sql(sql_candidate)
            cols, rws = DatabaseService.execute_read_query(vsql, db_session)
            return vsql, cols, rws

        try:
            executed_sql, columns, rows = _validate_and_execute(generated_sql)
        except (SQLValidationError, DatabaseExecutionError) as first_err:
            logger.warning(
                "Initial SQL failed (%s). Starting self-healing. error=%s",
                type(first_err).__name__,
                first_err,
            )
            try:
                correction_messages = build_correction_messages(
                    user_query=query,
                    generated_sql=generated_sql,
                    error_message=str(first_err),
                    pruned_schema=pruned_schema,
                )
                corrected_sql = self.llm_agent.correct_sql(correction_messages)
                executed_sql, columns, rows = _validate_and_execute(corrected_sql)
                logger.info("Self-healing succeeded.")
            except (SQLValidationError, DatabaseExecutionError, LLMGenerationError) as retry_err:
                logger.error("Self-healing failed. error=%s", retry_err)
                # Re-raise as DatabaseExecutionError so the endpoint always returns
                # a consistent error type for pipeline failures.
                raise DatabaseExecutionError(
                    f"Query failed and self-correction could not resolve it. "
                    f"Original: {first_err}. Correction attempt: {retry_err}"
                )

        # ── Step 9: Summarization ─────────────────────────────────────────────
        results_json = ResponseFormatter.format_results_for_llm(columns, rows)
        summary_messages = build_summary_messages(query, executed_sql, results_json)
        summary = self.llm_agent.summarize(summary_messages)

        # ── Step 10: Cache + history ──────────────────────────────────────────
        execution_time_ms = round((time.monotonic() - start_time) * 1000, 2)
        logger.info(
            "Query processed. domain=%s execution_time_ms=%.1f rows=%d",
            domain.value,
            execution_time_ms,
            len(rows),
        )

        result: Dict[str, Any] = {
            "query": query,
            "generated_sql": executed_sql,
            "columns": columns,
            "rows": rows,
            "summary": summary,
            "domain": domain.value,
            "execution_time_ms": execution_time_ms,
        }

        # Bug Fix 5 (cont.): Store result WITHOUT execution_time_ms so that
        # cache hits don't inherit the original request's DB latency figure.
        cacheable = {k: v for k, v in result.items() if k != "execution_time_ms"}
        _result_cache.set(cache_key, cacheable)
        _update_history(session_id, query, summary)

        return result
