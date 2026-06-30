import decimal
import datetime
import logging
import time
from typing import Dict, List, Any, Tuple, Callable

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.core.config import settings
from backend.app.core.exceptions import DatabaseExecutionError
from backend.app.services.sql_validator import validate_sql

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("backend.audit")

# Semantic hooks registry for custom business-rule checks
_SEMANTIC_VALIDATION_HOOKS: List[Callable[[str, Any], None]] = []


def register_semantic_hook(hook: Callable[[str, Any], None]) -> None:
    """
    Registers a validation callback hook for future semantic checks.
    The callback signature should be: callback(sql_query, db_session) -> None
    """
    if hook not in _SEMANTIC_VALIDATION_HOOKS:
        _SEMANTIC_VALIDATION_HOOKS.append(hook)
        logger.info(f"Registered semantic validation hook: {hook.__name__}")


def make_serializable(val: Any) -> Any:
    """
    Converts database-specific types (Decimal, Date, DateTime, bytes)
    into standard JSON-serializable Python primitives.
    """
    if isinstance(val, decimal.Decimal):
        return float(val)
    elif isinstance(val, (datetime.datetime, datetime.date)):
        return val.isoformat()
    elif isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore")
    return val


class DatabaseService:
    """
    Production-grade Database Execution Service.
    Enforces strict timeouts, audit logs execution telemetry, and supports validation safety.
    """

    @staticmethod
    def execute_explain(sql: str, db_session) -> Tuple[List[str], List[List[Any]]]:
        """
        Executes an EXPLAIN query to check query syntax and analyze execution plan.
        Raises DatabaseExecutionError if query planning fails.
        """
        explain_sql = f"EXPLAIN {sql}"
        try:
            result = db_session.execute(text(explain_sql))
            columns = list(result.keys())
            rows = [list(row) for row in result.fetchall()]
            return columns, rows
        except SQLAlchemyError as e:
            logger.warning(f"Database EXPLAIN failed for query: {sql}. Error: {e}")
            raise DatabaseExecutionError(str(e.orig) if hasattr(e, "orig") else str(e))

    @staticmethod
    def execute_read_query(
        sql: str,
        db_session,
        params: dict | None = None,
        run_explain: bool = False
    ) -> Tuple[List[str], List[List[Any]]]:
        """
        Validates the query, sets execution limits, applies statement timeouts,
        runs dry-run checks, executes the read query, and returns columns and formatted serializable rows.
        """
        start_time = time.perf_counter()

        # 1. Enforce safety validation (Anti-bypass security checkpoint)
        validated_sql = validate_sql(sql)

        # 2. Run registered semantic validation hooks (Business logic checks)
        for hook in _SEMANTIC_VALIDATION_HOOKS:
            try:
                hook(validated_sql, db_session)
            except Exception as e:
                logger.error(f"Semantic validation hook failed: {e}")
                raise DatabaseExecutionError(f"Semantic Validation Failure: {e}")

        # 3. Apply statement timeout at MySQL session level
        timeout_ms = int(settings.DB_QUERY_TIMEOUT * 1000)
        try:
            db_session.execute(text(f"SET max_execution_time = {timeout_ms}"))
        except SQLAlchemyError as e:
            logger.warning(f"Failed to set max_execution_time timeout limit: {e}")

        # 4. Optional EXPLAIN before execution (for validation/logging)
        if run_explain:
            # Bug Fix 4: was `self.execute_explain(...)` — `self` was the class
            # object (not an instance) due to the incorrect @classmethod decorator.
            DatabaseService.execute_explain(validated_sql, db_session)

        # 5. Run query with yield_per to stream row chunks safely
        try:
            # yield_per prevents fetching all elements into memory at once
            stmt = text(validated_sql).execution_options(yield_per=100)
            result = db_session.execute(stmt, params or {})
            columns = list(result.keys())
            
            rows = []
            for row in result:
                rows.append([make_serializable(val) for val in row])
                
            duration_ms = (time.perf_counter() - start_time) * 1000
            
            # Telemetry logging
            logger.info(
                "Query executed. Rows returned: %d | Latency: %.2fms",
                len(rows),
                duration_ms
            )
            
            # Audit logging trail
            audit_logger.info(
                "AUDIT - SQL Executed: %s | Params: %s | Rows: %d | Latency: %.2fms | Status: SUCCESS",
                validated_sql.replace("\n", " "),
                params,
                len(rows),
                duration_ms
            )
            
            # Warn if execution was slow (exceeds half of total timeout)
            if duration_ms > (timeout_ms / 2):
                logger.warning(
                    "Slow query detected (Latency: %.2fms). Query: %s",
                    duration_ms,
                    validated_sql
                )
                
            return columns, rows

        except SQLAlchemyError as e:
            duration_ms = (time.perf_counter() - start_time) * 1000
            error_msg = str(e.orig) if hasattr(e, "orig") else str(e)
            
            # Audit log failures
            audit_logger.error(
                "AUDIT - SQL Failed: %s | Params: %s | Latency: %.2fms | Error: %s | Status: FAILED",
                validated_sql.replace("\n", " "),
                params,
                duration_ms,
                error_msg
            )
            
            logger.error(f"Failed executing query '{validated_sql}'. Error: {e}")
            raise DatabaseExecutionError(error_msg)
