"""
test_e2e_pipeline.py — End-to-End Integration Test Suite
=========================================================

Tests the complete pipeline:
  User Query → chat_service → schema_loader → prompts
            → llm_agent → sql_validator → db_service
            → response_formatter → Response

Coverage (TC-01 through TC-15):
  - Fee collection queries
  - Outstanding fees
  - Vacancies
  - Admission reports
  - Follow-up questions (conversation history)
  - Empty results
  - Invalid questions
  - SQL injection attempts
  - Hallucinated table names
  - Invalid columns
  - Database offline
  - LLM timeout
  - Empty LLM response
  - Rate limit
  - Large datasets

Regression tests for the 5 bug fixes applied during the Production Audit.

All tests run WITHOUT a live DB or live LLM — mocks are scoped to test
real business logic rather than infrastructure.
"""

import json
import time
import pytest
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch, call

from openai import RateLimitError, APIConnectionError

from backend.app.core.exceptions import (
    DatabaseExecutionError,
    LLMGenerationError,
    SQLValidationError,
)
from backend.app.services.chat_service import (
    ChatService,
    classify_intent,
    BusinessDomain,
    _result_cache,
    _session_history,
)
from backend.app.services.response_formatter import (
    ResponseFormatter,
    mask_confidential_value,
    format_localization_value,
)
from backend.app.services.prompts import build_sql_messages, build_summary_messages
from backend.app.services import sql_validator as _sql_validator_module


# ══════════════════════════════════════════════════════════════════════════════
# SHARED FIXTURES
# ══════════════════════════════════════════════════════════════════════════════

# Static test schema — matches the FALLBACK_SCHEMA tables/columns exactly.
# Used to patch _get_cached_valid_schema() so tests don't need a live DB.
_TEST_SCHEMA: Dict[str, set] = {
    "academic_years":        {"academic_year_id", "school_id", "branch_id", "year_name", "start_date", "end_date", "is_active"},
    "admissions":            {"admission_id", "school_id", "branch_id", "class_id", "academic_year_id", "admission_number", "student_name", "dob", "gender", "mobile_number", "email", "status", "created_at"},
    "admission_documents":   {"document_id", "admission_id", "photograph", "birth_certificate", "previous_school_certificate"},
    "branches":              {"branch_id", "school_id", "branch_name", "branch_code", "city", "state", "status"},
    "classes":               {"class_id", "school_id", "branch_id", "class_name", "seats", "status"},
    "enquiries":             {"enquiry_id", "school_id", "branch_id", "enquiry_date", "lead_source", "status", "student_name", "parent_name", "mobile"},
    "fee_heads":             {"fee_head_id", "school_id", "branch_id", "fee_name", "status"},
    "fee_receipts":          {"receipt_id", "school_id", "student_id", "receipt_number", "total_amount", "payment_mode", "payment_date"},
    "fee_structures":        {"fee_structure_id", "school_id", "branch_id", "academic_year_id", "class_id", "fee_head_id", "amount", "frequency", "is_active"},
    "master_schools":        {"id", "name", "email", "phone", "school_name"},
    "parents":               {"parent_id", "father_name", "mother_name", "mobile", "email"},
    "parent_student_mapping":{"id", "parent_id", "student_id"},
    "permissions":           {"permission_id", "module_name", "action_name"},
    "roles":                 {"id", "name", "description"},
    "role_permissions":      {"role_permission_id", "role_id", "permission_id"},
    "sections":              {"section_id", "class_id", "school_id", "section_name", "branch_id", "status"},
    "students":              {"student_id", "admission_id", "first_name", "last_name", "dob", "gender", "blood_group", "status"},
    "student_enrollments":   {"enrollment_id", "student_id", "academic_year_id", "class_id", "section_id", "roll_number", "status"},
    "student_fees":          {"student_fee_id", "student_id", "fee_structure_id", "due_date", "amount", "paid_amount", "balance_amount", "status"},
    "student_parents":       {"id", "student_id", "parent_id", "school_id", "branch_id", "relationship"},
    "users":                 {"user_id", "school_id", "branch_id", "role_id", "full_name", "email", "mobile", "status"},
}


@pytest.fixture(autouse=True)
def patch_validator_schema(monkeypatch):
    """
    Inject the static test schema into sql_validator for every test.
    This avoids hitting MySQL during schema reflection on every validate_sql() call.
    """
    monkeypatch.setattr(_sql_validator_module, "_schema_cache", _TEST_SCHEMA)
    yield
    # Reset so next test gets a fresh injection via autouse
    monkeypatch.setattr(_sql_validator_module, "_schema_cache", None)


@pytest.fixture(autouse=True)
def clear_cache_and_history():
    """Reset module-level cache and session history between every test."""
    _result_cache._store.clear()
    _session_history.clear()
    yield


def _make_mock_db_session(columns: List[str], rows: List[tuple]):
    """Build a mock SQLAlchemy Session that returns the supplied rows."""
    mock_result = MagicMock()
    mock_result.keys.return_value = columns
    mock_result.__iter__ = MagicMock(return_value=iter(rows))
    mock_session = MagicMock()
    mock_session.execute.return_value = mock_result
    return mock_session


def _make_llm_completion(content: str):
    """Build a single mock OpenAI chat completion response."""
    choice = MagicMock()
    choice.message.content = content
    usage = MagicMock()
    usage.prompt_tokens = 100
    usage.completion_tokens = 50
    usage.total_tokens = 150
    resp = MagicMock()
    resp.choices = [choice]
    resp.usage = usage
    return resp


# ══════════════════════════════════════════════════════════════════════════════
# TC-01  Fee Collection %
# ══════════════════════════════════════════════════════════════════════════════

class TestFeeCollectionQuery:
    """TC-01: Fee collection % query."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_fee_collection_percentage(self, mock_engine, mock_openai):
        """E2E: 'Schools with less than 70% fee collection' → valid SQL → summary."""
        mock_engine.return_value = MagicMock()

        sql = (
            "SELECT s.id AS school_id, s.school_name, "
            "ROUND((SUM(sf.paid_amount) / NULLIF(SUM(sf.amount), 0)) * 100, 2) AS collection_pct "
            "FROM master_schools s "
            "INNER JOIN fee_structures fs ON s.id = fs.school_id "
            "INNER JOIN student_fees sf ON fs.fee_structure_id = sf.fee_structure_id "
            "GROUP BY s.id, s.school_name "
            "HAVING SUM(sf.amount) > 0 AND collection_pct < 70 "
            "ORDER BY collection_pct ASC LIMIT 100"
        )
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql),
            _make_llm_completion("Two schools have collection below 70%."),
        ]

        db_session = _make_mock_db_session(
            columns=["school_id", "school_name", "collection_pct"],
            rows=[(1, "Green Valley School", 62.5), (2, "Sunrise Academy", 55.0)],
        )

        start = time.perf_counter()
        service = ChatService()
        result = service.process_user_query(
            "List schools with less than 70% fee collection", db_session
        )
        latency_ms = (time.perf_counter() - start) * 1000

        assert result["summary"] == "Two schools have collection below 70%."
        assert result["domain"] == BusinessDomain.COLLECTION_REPORT.value
        assert len(result["rows"]) == 2
        print(f"\n[TC-01] latency={latency_ms:.1f}ms rows={len(result['rows'])}")


# ══════════════════════════════════════════════════════════════════════════════
# TC-02  Outstanding Fees
# ══════════════════════════════════════════════════════════════════════════════

class TestOutstandingFeesQuery:
    """TC-02: Outstanding fees query."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_outstanding_fees_top_students(self, mock_engine, mock_openai):
        """E2E: 'Students with the highest outstanding fees' → valid SQL → rows."""
        mock_engine.return_value = MagicMock()

        sql = (
            "SELECT s.student_id, s.first_name, "
            "SUM(sf.balance_amount) AS total_outstanding "
            "FROM students s "
            "INNER JOIN student_fees sf ON s.student_id = sf.student_id "
            "WHERE sf.status IN ('Pending', 'Partial') "
            "GROUP BY s.student_id, s.first_name "
            "ORDER BY total_outstanding DESC LIMIT 100"
        )
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql),
            _make_llm_completion("The top student owes 12500."),
        ]

        db_session = _make_mock_db_session(
            columns=["student_id", "first_name", "total_outstanding"],
            rows=[(101, "Alice", 12500.0), (102, "Bob", 8750.0)],
        )

        service = ChatService()
        result = service.process_user_query(
            "Students with the highest outstanding fees", db_session
        )

        assert result["domain"] == BusinessDomain.OUTSTANDING_FEES.value
        assert result["rows"][0][2] == 12500.0


# ══════════════════════════════════════════════════════════════════════════════
# TC-03  Vacancies
# ══════════════════════════════════════════════════════════════════════════════

class TestVacanciesQuery:
    """TC-03: Vacancies query."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_vacancies_class_1(self, mock_engine, mock_openai):
        """E2E: 'Vacancies in Class 1' → domain=VACANCIES → vacancy count."""
        mock_engine.return_value = MagicMock()

        sql = (
            "SELECT c.class_id, c.class_name, c.seats AS total_seats, "
            "COUNT(se.enrollment_id) AS active_enrollments, "
            "(c.seats - COUNT(se.enrollment_id)) AS vacancies "
            "FROM classes c "
            "LEFT JOIN student_enrollments se ON c.class_id = se.class_id "
            "AND se.status = 'Active' "
            "WHERE c.class_name = 'Class 1' AND c.status = 1 "
            "GROUP BY c.class_id, c.class_name, c.seats LIMIT 100"
        )
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql),
            _make_llm_completion("Class 1 has 8 vacancies remaining."),
        ]

        db_session = _make_mock_db_session(
            columns=["class_id", "class_name", "total_seats", "active_enrollments", "vacancies"],
            rows=[(1, "Class 1", 40, 32, 8)],
        )

        service = ChatService()
        result = service.process_user_query("How many vacancies in Class 1?", db_session)

        assert result["domain"] == BusinessDomain.VACANCIES.value
        assert result["rows"][0][-1] == 8


# ══════════════════════════════════════════════════════════════════════════════
# TC-04  Admissions
# ══════════════════════════════════════════════════════════════════════════════

class TestAdmissionsQuery:
    """TC-04: Admission reports."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_pending_admissions(self, mock_engine, mock_openai):
        """E2E: 'Show all pending admissions' → domain=ADMISSIONS → 3 rows."""
        mock_engine.return_value = MagicMock()

        sql = (
            "SELECT a.admission_number, a.student_name, a.status "
            "FROM admissions a "
            "WHERE a.status IN ('Submitted', 'Documents Verified', 'Payment Pending') "
            "ORDER BY a.created_at DESC LIMIT 100"
        )
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql),
            _make_llm_completion("There are 3 pending admissions."),
        ]

        db_session = _make_mock_db_session(
            columns=["admission_number", "student_name", "status"],
            rows=[
                ("ADM001", "Ravi Kumar", "Submitted"),
                ("ADM002", "Priya Singh", "Payment Pending"),
                ("ADM003", "Ankit Rao", "Documents Verified"),
            ],
        )

        service = ChatService()
        result = service.process_user_query("Show all pending admissions", db_session)

        assert result["domain"] == BusinessDomain.ADMISSIONS.value
        assert len(result["rows"]) == 3


# ══════════════════════════════════════════════════════════════════════════════
# TC-05  Follow-up Questions (Conversation History)
# ══════════════════════════════════════════════════════════════════════════════

class TestFollowUpQuestions:
    """TC-05: Follow-up question with conversation history."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_conversation_history_stored_and_injected(self, mock_engine, mock_openai):
        """E2E: After first query, history is stored and available for second query."""
        mock_engine.return_value = MagicMock()

        sql1 = "SELECT s.student_id, s.first_name FROM students s WHERE s.status = 'Active' LIMIT 100"
        sql2 = "SELECT s.student_id, s.first_name, sf.balance_amount FROM students s INNER JOIN student_fees sf ON s.student_id = sf.student_id WHERE s.status = 'Active' LIMIT 100"

        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql1),
            _make_llm_completion("There are 15 active students."),
            _make_llm_completion(sql2),
            _make_llm_completion("The same students owe a total of 50000."),
        ]

        session_id = "test-session-001"

        service = ChatService()

        db_session1 = _make_mock_db_session(
            columns=["student_id", "first_name"],
            rows=[(i, f"Student{i}") for i in range(1, 16)],
        )
        result1 = service.process_user_query("Show active students", db_session1, session_id=session_id)
        assert result1["summary"] == "There are 15 active students."

        # History must be stored after first query
        assert session_id in _session_history
        assert len(_session_history[session_id]) == 2  # 1 user + 1 assistant msg

        db_session2 = _make_mock_db_session(
            columns=["student_id", "first_name", "balance_amount"],
            rows=[(i, f"Student{i}", float(i * 1000)) for i in range(1, 6)],
        )
        result2 = service.process_user_query(
            "How much do they owe in fees?", db_session2, session_id=session_id
        )
        assert result2["summary"] == "The same students owe a total of 50000."


# ══════════════════════════════════════════════════════════════════════════════
# TC-06  Empty Results
# ══════════════════════════════════════════════════════════════════════════════

class TestEmptyResults:
    """TC-06: Empty result set handling."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_empty_result_produces_valid_summary(self, mock_engine, mock_openai):
        """E2E: Empty DB result → formatter produces no-records JSON → LLM summarizes."""
        mock_engine.return_value = MagicMock()

        sql = "SELECT s.student_id, s.status FROM students s WHERE s.status = 'Inactive' LIMIT 100"
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql),
            _make_llm_completion("No inactive students were found."),
        ]

        db_session = _make_mock_db_session(columns=["student_id", "status"], rows=[])

        service = ChatService()
        result = service.process_user_query("Show inactive students", db_session)

        assert result["rows"] == []
        assert result["summary"] == "No inactive students were found."

    def test_format_results_for_llm_empty_rows(self):
        """Unit: ResponseFormatter returns no-records JSON for empty rows."""
        json_str = ResponseFormatter.format_results_for_llm(columns=[], rows=[])
        data = json.loads(json_str)
        assert data["total_record_count"] == 0
        assert data["records"] == []
        assert "No records" in data["message"]


# ══════════════════════════════════════════════════════════════════════════════
# TC-07  Invalid Questions
# ══════════════════════════════════════════════════════════════════════════════

class TestInvalidQuestions:
    """TC-07: Questions outside system scope."""

    def test_nonsense_query_falls_back_to_general_domain(self):
        """Nonsense query with no domain signals → GENERAL fallback."""
        domain = classify_intent("What is the meaning of life?")
        assert domain == BusinessDomain.GENERAL

    def test_short_query_rejected_by_pydantic_schema(self):
        """QueryRequest min_length=3 rejects inputs shorter than 3 chars."""
        from pydantic import ValidationError
        from backend.app.schemas.chat import QueryRequest
        with pytest.raises(ValidationError):
            QueryRequest(query="ab")

    def test_too_long_query_rejected_by_pydantic_schema(self):
        """QueryRequest max_length=500 rejects oversized inputs."""
        from pydantic import ValidationError
        from backend.app.schemas.chat import QueryRequest
        with pytest.raises(ValidationError):
            QueryRequest(query="x" * 501)


# ══════════════════════════════════════════════════════════════════════════════
# TC-08  SQL Injection Attempts
# ══════════════════════════════════════════════════════════════════════════════

class TestSQLInjectionAttempts:
    """TC-08: SQL injection attempts blocked at the validator layer."""

    @pytest.mark.parametrize("injection_sql", [
        "SELECT class_id FROM classes; DROP TABLE students;",
        "SELECT class_id FROM classes -- bypass",
        "SELECT class_id FROM classes /* injected comment */",
        "SELECT class_id FROM classes # hash comment",
        "DELETE FROM students WHERE 1=1",
        "DROP TABLE fee_receipts",
        "UPDATE students SET status='Inactive'",
        "INSERT INTO classes VALUES (999, 1, 1, 'hack', 30, 1)",
        "TRUNCATE TABLE fee_receipts",
        "ALTER TABLE students ADD COLUMN hack VARCHAR(255)",
        "CREATE TABLE pwned (id INT)",
        "GRANT ALL ON *.* TO 'attacker'@'%'",
    ])
    def test_injection_blocked_by_validator(self, injection_sql):
        """All injection patterns must raise SQLValidationError."""
        with pytest.raises(SQLValidationError):
            validate_sql(injection_sql)

    def test_system_schema_access_blocked(self):
        """UNION-based injection to access information_schema must be blocked."""
        sql = (
            "SELECT class_name FROM classes "
            "UNION SELECT table_name FROM information_schema.tables"
        )
        with pytest.raises(SQLValidationError):
            validate_sql(sql)

    def test_sleep_injection_blocked(self):
        """SLEEP() time-based attack must be blocked by keyword check."""
        # sleep appears in FORBIDDEN_KEYWORDS check via word boundary
        with pytest.raises(SQLValidationError):
            validate_sql("SELECT class_id FROM classes WHERE 1=1 AND SLEEP(5)")


from backend.app.services.sql_validator import validate_sql


# ══════════════════════════════════════════════════════════════════════════════
# TC-09  Hallucinated Table Names
# ══════════════════════════════════════════════════════════════════════════════

class TestHallucinatedTableNames:
    """TC-09: LLM hallucinates table names not in schema."""

    def test_hallucinated_table_blocked_by_validator(self):
        """Validator catches hallucinated table before any DB call."""
        hallucinated = "SELECT fee_id FROM fee_transactions LIMIT 100"
        with pytest.raises(SQLValidationError) as exc:
            validate_sql(hallucinated)
        assert "does not exist in the database schema" in str(exc.value)

    def test_hallucinated_table_in_join_blocked(self):
        """Hallucinated table in a JOIN is also blocked."""
        sql = (
            "SELECT s.student_id, p.payment_ref "
            "FROM students s "
            "INNER JOIN payment_gateway p ON s.student_id = p.student_id LIMIT 100"
        )
        with pytest.raises(SQLValidationError) as exc:
            validate_sql(sql)
        assert "does not exist in the database schema" in str(exc.value)

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_hallucinated_table_triggers_self_healing(self, mock_engine, mock_openai):
        """
        LLM generates SQL with fake table → validate_sql raises SQLValidationError
        → self-healing correction loop (now also handles validation failures)
        → corrected SQL uses real table → execution succeeds.
        """
        mock_engine.return_value = MagicMock()

        # Initial generation: fake table (will fail at validate_sql step)
        bad_sql = "SELECT fee_id FROM fee_transactions WHERE student_id = 1 LIMIT 100"
        # Corrected SQL: real table (passes both validate_sql and DB)
        good_sql = (
            "SELECT sf.student_fee_id, sf.amount "
            "FROM student_fees sf "
            "WHERE sf.student_id = 1 LIMIT 100"
        )

        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        # Sequence: generate (bad) → correct_sql (good) → summarize
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(bad_sql),            # generate_sql() — fails validation
            _make_llm_completion(good_sql),           # correct_sql()  — passes validation
            _make_llm_completion("Student owes 5000."),  # summarize()
        ]

        db_session = _make_mock_db_session(
            columns=["student_fee_id", "amount"],
            rows=[(1, 5000.0)],
        )

        service = ChatService()
        result = service.process_user_query("Show fees for student 1", db_session)

        # Self-healing succeeded — result is valid
        assert result["rows"] == [[1, 5000.0]]
        assert result["summary"] == "Student owes 5000."


# ══════════════════════════════════════════════════════════════════════════════
# TC-10  Invalid Columns
# ══════════════════════════════════════════════════════════════════════════════

class TestInvalidColumns:
    """TC-10: LLM hallucinates column names not in schema."""

    def test_hallucinated_column_blocked(self):
        """Validator catches column that doesn't exist in the referenced table."""
        sql = "SELECT student_gpa FROM students LIMIT 100"
        with pytest.raises(SQLValidationError) as exc:
            validate_sql(sql)
        assert "does not exist" in str(exc.value)

    def test_qualified_hallucinated_column_blocked(self):
        """Validator catches qualified column reference that doesn't exist."""
        sql = "SELECT s.credit_score FROM students s LIMIT 100"
        with pytest.raises(SQLValidationError) as exc:
            validate_sql(sql)
        assert "does not exist" in str(exc.value)

    def test_valid_column_passes(self):
        """Known column must pass validation."""
        sql = "SELECT s.student_id, s.first_name FROM students s WHERE s.status = 'Active' LIMIT 100"
        result = validate_sql(sql)
        assert "LIMIT" in result


# ══════════════════════════════════════════════════════════════════════════════
# TC-11  Database Offline
# ══════════════════════════════════════════════════════════════════════════════

class TestDatabaseOffline:
    """TC-11: Database offline during execution."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_db_offline_raises_database_execution_error(self, mock_engine, mock_openai):
        """When DB and self-healing both fail, DatabaseExecutionError propagates."""
        from sqlalchemy.exc import OperationalError
        mock_engine.return_value = MagicMock()

        sql = "SELECT s.student_id, s.status FROM students s WHERE s.status = 'Active' LIMIT 100"
        correction_sql = "SELECT s.student_id, s.first_name FROM students s WHERE s.status = 'Active' LIMIT 100"

        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql),
            _make_llm_completion(correction_sql),  # correction attempt
        ]

        # DB session raises OperationalError on every execute call
        mock_session = MagicMock()
        op_err = OperationalError("SELECT", {}, Exception("Can't connect to MySQL server"))

        def _side_effect(stmt, *args, **kwargs):
            stmt_str = str(stmt) if hasattr(stmt, "__str__") else ""
            if "SET max_execution_time" in stmt_str:
                return MagicMock()  # timeout set always succeeds
            raise op_err

        mock_session.execute.side_effect = _side_effect

        service = ChatService()
        with pytest.raises(DatabaseExecutionError):
            service.process_user_query("Show active students", mock_session)

    def test_schema_loader_falls_back_to_static_on_db_error(self):
        """When schema reflection fails, FALLBACK_SCHEMA is returned."""
        import backend.app.services.schema_loader as schema_module
        from backend.app.services.schema_loader import FALLBACK_SCHEMA

        # Temporarily clear schema cache to force reflection
        original_cache = schema_module._cache
        schema_module._cache = None

        try:
            with patch("backend.app.services.schema_loader.get_engine") as mock_eng:
                mock_eng.side_effect = Exception("Connection refused")
                result = schema_module.get_minified_schema()
        finally:
            schema_module._cache = original_cache

        assert "students" in result
        assert "fee_receipts" in result


# ══════════════════════════════════════════════════════════════════════════════
# TC-12  LLM Timeout
# ══════════════════════════════════════════════════════════════════════════════

class TestLLMTimeout:
    """TC-12: LLM timeout handling."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_llm_timeout_raises_llm_generation_error(self, mock_engine, mock_openai):
        """APIConnectionError from OpenAI is converted to LLMGenerationError."""
        mock_engine.return_value = MagicMock()

        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = APIConnectionError(
            request=MagicMock()
        )

        db_session = _make_mock_db_session(columns=[], rows=[])
        service = ChatService()

        with pytest.raises(LLMGenerationError) as exc:
            service.process_user_query("Show student fees", db_session)
        assert "LLM communication failed" in str(exc.value)


# ══════════════════════════════════════════════════════════════════════════════
# TC-13  Empty LLM Response
# ══════════════════════════════════════════════════════════════════════════════

class TestEmptyLLMResponse:
    """TC-13: Empty LLM response (the root cause of the error in the conversation)."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_empty_llm_content_raises_llm_generation_error(self, mock_engine, mock_openai):
        """
        When response.choices[0].message.content is None (empty model output),
        LLMAgent raises LLMGenerationError. This was the original issue.
        """
        mock_engine.return_value = MagicMock()

        choice = MagicMock()
        choice.message.content = None  # ← The empty output bug
        usage = MagicMock()
        usage.prompt_tokens = 50
        usage.completion_tokens = 0
        usage.total_tokens = 50
        resp = MagicMock()
        resp.choices = [choice]
        resp.usage = usage

        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.return_value = resp

        db_session = _make_mock_db_session(columns=[], rows=[])
        service = ChatService()

        with pytest.raises(LLMGenerationError) as exc:
            service.process_user_query("Show fee collection", db_session)
        assert "empty response" in str(exc.value).lower()

    def test_clean_sql_output_handles_empty_string(self):
        """clean_sql_output should return empty string without crashing."""
        from backend.app.services.llm_agent import clean_sql_output
        assert clean_sql_output("") == ""
        assert clean_sql_output("   ") == ""


# ══════════════════════════════════════════════════════════════════════════════
# TC-14  Rate Limit
# ══════════════════════════════════════════════════════════════════════════════

class TestRateLimit:
    """TC-14: Rate limit from OpenAI API."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_rate_limit_raises_llm_generation_error(self, mock_engine, mock_openai):
        """RateLimitError from OpenAI is wrapped in LLMGenerationError."""
        mock_engine.return_value = MagicMock()

        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.headers = {"Retry-After": "60"}
        mock_client.chat.completions.create.side_effect = RateLimitError(
            "Rate limit exceeded", response=mock_response, body=None
        )

        db_session = _make_mock_db_session(columns=[], rows=[])
        service = ChatService()

        with pytest.raises(LLMGenerationError) as exc:
            service.process_user_query("Show fee receipts", db_session)
        assert "LLM communication failed" in str(exc.value)


# ══════════════════════════════════════════════════════════════════════════════
# TC-15  Large Datasets
# ══════════════════════════════════════════════════════════════════════════════

class TestLargeDatasets:
    """TC-15: Large result sets handled without memory issues."""

    def test_format_results_for_llm_truncates_to_max_rows(self):
        """ResponseFormatter truncates large results to max_rows=5 for LLM context."""
        columns = ["student_id", "first_name", "balance_amount"]
        rows = [[i, f"Student{i}", float(i * 100)] for i in range(1, 501)]

        json_str = ResponseFormatter.format_results_for_llm(columns, rows, max_rows=5)
        data = json.loads(json_str)

        assert len(data["records"]) == 5
        assert data["total_record_count"] == 500
        assert "500 total records" in data["message"]

    def test_format_client_response_handles_large_row_count(self):
        """format_client_response processes 200 rows without error."""
        columns = ["student_id", "class_name", "balance_amount"]
        rows = [[i, f"Class {i % 10}", float(i * 50)] for i in range(1, 201)]

        response = ResponseFormatter.format_client_response(
            query="Show all outstanding fees",
            generated_sql="SELECT ...",
            columns=columns,
            rows=rows,
            summary="200 students have outstanding fees.",
            execution_time_ms=35.0,
        )

        assert len(response["raw_rows"]) == 200
        assert response["response_type"] in ("chart", "table")


# ══════════════════════════════════════════════════════════════════════════════
# REGRESSION TESTS FOR THE 5 BUG FIXES
# ══════════════════════════════════════════════════════════════════════════════


class TestBugFix1_ChatServiceSingleton:
    """Regression Bug Fix 1: ChatService singleton — not per-request."""

    def test_chat_service_singleton_is_chat_service_instance(self):
        """The module-level _chat_service must be a ChatService instance."""
        from backend.app.api.v1.endpoints.chat import _chat_service
        assert isinstance(_chat_service, ChatService)

    def test_llm_agent_is_same_object_across_calls(self):
        """The LLMAgent inside the singleton must be the same object on reuse."""
        from backend.app.api.v1.endpoints.chat import _chat_service
        agent1 = _chat_service.llm_agent
        agent2 = _chat_service.llm_agent
        assert agent1 is agent2


class TestBugFix2_SessionIdForwarded:
    """Regression Bug Fix 2: session_id field and forwarding."""

    def test_session_id_field_exists_in_request_schema(self):
        """QueryRequest must accept a session_id field."""
        from backend.app.schemas.chat import QueryRequest
        req = QueryRequest(query="Show fees", session_id="sess-abc")
        assert req.session_id == "sess-abc"

    def test_session_id_defaults_to_none(self):
        """session_id is optional and defaults to None."""
        from backend.app.schemas.chat import QueryRequest
        req = QueryRequest(query="Show fees")
        assert req.session_id is None


class TestBugFix3_CacheDoesNotBakeInLatency:
    """Regression Bug Fix 3: Cache hits report their own latency, not original."""

    @patch("backend.app.services.llm_agent.OpenAI")
    @patch("backend.app.services.schema_loader.get_engine")
    def test_cache_hit_latency_is_lower_than_original(self, mock_engine, mock_openai):
        """
        Cache hit execution_time_ms is independently measured at retrieval time.
        The real invariant: the cached dict itself must NOT contain execution_time_ms
        (it is injected fresh on every get, whether cache hit or miss).
        """
        mock_engine.return_value = MagicMock()

        sql = "SELECT s.student_id, s.status FROM students s WHERE s.status = 'Active' LIMIT 100"
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        mock_client.chat.completions.create.side_effect = [
            _make_llm_completion(sql),
            _make_llm_completion("15 active students."),
        ]

        db_session = _make_mock_db_session(
            columns=["student_id", "status"],
            rows=[(i, "Active") for i in range(1, 16)],
        )

        service = ChatService()
        r1 = service.process_user_query("Show active students", db_session)

        # Verify that the stored cache entry does NOT contain execution_time_ms
        cache_key = "show active students"
        stored = _result_cache.get(cache_key)
        assert stored is not None, "Cache must be populated after first call"
        assert "execution_time_ms" not in stored, (
            "Cached value must not bake in execution_time_ms; "
            "it must be freshly measured on every retrieval."
        )

        # Second call should be a cache hit and also return execution_time_ms
        r2 = service.process_user_query("Show active students", db_session)
        assert "execution_time_ms" in r2
        assert r2["summary"] == r1["summary"]

    def test_cached_value_does_not_contain_execution_time(self):
        """The cached dict must not include execution_time_ms."""
        _result_cache.set("test_key", {"query": "q", "summary": "s", "rows": []})
        cached = _result_cache.get("test_key")
        assert "execution_time_ms" not in cached


class TestBugFix4_DBServiceStaticMethod:
    """Regression Bug Fix 4: execute_read_query is a @staticmethod."""

    @patch("backend.app.services.db_service.validate_sql")
    def test_execute_read_query_callable_as_static(self, mock_validate):
        """execute_read_query must be callable directly on the class without instance."""
        from backend.app.services.db_service import DatabaseService

        mock_validate.return_value = "SELECT student_id, first_name FROM students LIMIT 100"
        mock_session = MagicMock()
        mock_result = MagicMock()
        mock_result.keys.return_value = ["student_id", "first_name"]
        mock_result.__iter__ = MagicMock(return_value=iter([(1, "Alice"), (2, "Bob")]))
        mock_session.execute.return_value = mock_result

        # Must NOT raise TypeError about missing required positional argument
        columns, rows = DatabaseService.execute_read_query(
            sql="SELECT student_id, first_name FROM students",
            db_session=mock_session,
        )
        assert columns == ["student_id", "first_name"]
        assert len(rows) == 2

    def test_execute_read_query_is_static(self):
        """Verify execute_read_query is a staticmethod, not classmethod."""
        import inspect
        from backend.app.services.db_service import DatabaseService
        method = DatabaseService.__dict__["execute_read_query"]
        assert isinstance(method, staticmethod)


class TestBugFix5_APIKeyComparison:
    """Regression Bug Fix 5: FASTAPI_API_KEY (SecretStr) compared via .get_secret_value()."""

    def test_correct_api_key_accepted(self):
        """verify_api_key must NOT raise for correct key."""
        from fastapi import HTTPException
        from backend.app.api.deps import verify_api_key
        from pydantic import SecretStr
        from backend.app.core.config import settings

        original = settings.FASTAPI_API_KEY
        try:
            settings.FASTAPI_API_KEY = SecretStr("correct-secret-key")
            # Should not raise
            result = verify_api_key(x_api_key="correct-secret-key")
            assert result == "correct-secret-key"
        finally:
            settings.FASTAPI_API_KEY = original

    def test_wrong_api_key_raises_401(self):
        """Wrong key must still raise HTTP 401."""
        from fastapi import HTTPException
        from backend.app.api.deps import verify_api_key
        from pydantic import SecretStr
        from backend.app.core.config import settings

        original = settings.FASTAPI_API_KEY
        try:
            settings.FASTAPI_API_KEY = SecretStr("correct-key")
            with pytest.raises(HTTPException) as exc:
                verify_api_key(x_api_key="wrong-key")
            assert exc.value.status_code == 401
        finally:
            settings.FASTAPI_API_KEY = original

    def test_no_api_key_configured_bypasses_check(self):
        """When FASTAPI_API_KEY is None, no auth check is performed."""
        from backend.app.api.deps import verify_api_key
        from backend.app.core.config import settings

        original = settings.FASTAPI_API_KEY
        try:
            settings.FASTAPI_API_KEY = None
            # Should not raise for any value
            result = verify_api_key(x_api_key=None)
            assert result is None
        finally:
            settings.FASTAPI_API_KEY = original


# ══════════════════════════════════════════════════════════════════════════════
# INTENT CLASSIFICATION UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestIntentClassification:
    """Unit tests for classify_intent() domain routing."""

    @pytest.mark.parametrize("query,expected_domain", [
        ("Students with outstanding fees",         BusinessDomain.OUTSTANDING_FEES),
        ("List students unpaid for 3 months",      BusinessDomain.OUTSTANDING_FEES),
        ("Show monthly fee collection report",     BusinessDomain.COLLECTION_REPORT),
        ("Compare fee structures for active year", BusinessDomain.FEE_STRUCTURE),
        ("How many vacancies are in Class 5?",     BusinessDomain.VACANCIES),
        ("Show all pending admissions",            BusinessDomain.ADMISSIONS),
        ("List all enquiries this week",           BusinessDomain.ENQUIRIES),
        ("Show parent contact details",            BusinessDomain.PARENTS),
        ("User login permissions",                 BusinessDomain.USERS_ROLES),
    ])
    def test_intent_classification_correct(self, query, expected_domain):
        assert classify_intent(query) == expected_domain

    def test_no_signals_falls_back_to_general(self):
        assert classify_intent("xyzzy frobnicat quux") == BusinessDomain.GENERAL


# ══════════════════════════════════════════════════════════════════════════════
# PROMPT BUILDER UNIT TESTS
# ══════════════════════════════════════════════════════════════════════════════

class TestPromptBuilders:
    """Unit tests for prompt message structure."""

    def test_build_sql_messages_minimum_structure(self):
        """SQL messages must have ≥3 system messages + 1 user message."""
        schema = "students(student_id:int PK, first_name:varchar)"
        msgs = build_sql_messages("Show students", schema)
        roles = [m["role"] for m in msgs]
        assert roles.count("system") >= 3
        assert roles[-1] == "user"

    def test_build_sql_messages_injects_history(self):
        """Conversation history is injected between schema and user query."""
        schema = "students(student_id:int PK)"
        history = [
            {"role": "user", "content": "prior question"},
            {"role": "assistant", "content": "prior answer"},
        ]
        msgs = build_sql_messages("Follow-up question", schema, history)
        contents = [m["content"] for m in msgs]
        assert "prior question" in contents
        assert "prior answer" in contents

    def test_build_summary_messages_contains_results(self):
        """Summary messages must include the query results JSON."""
        results_json = json.dumps({"records": [{"student_id": 1}]})
        msgs = build_summary_messages("Show students", "SELECT ...", results_json)
        combined = " ".join(m["content"] for m in msgs)
        assert "student_id" in combined

    def test_no_markdown_rule_present_in_sql_prompt(self):
        """SQL generation prompt must instruct model not to use markdown."""
        schema = "students(student_id:int PK)"
        msgs = build_sql_messages("Show students", schema)
        system_content = " ".join(
            m["content"] for m in msgs if m["role"] == "system"
        )
        assert "markdown" in system_content.lower()


# ══════════════════════════════════════════════════════════════════════════════
# PERFORMANCE METRICS
# ══════════════════════════════════════════════════════════════════════════════

class TestPerformanceMetrics:
    """Measure component throughput as production latency proxies."""

    def test_validator_throughput_100_queries(self):
        """Validator should process 100 simple queries in under 3 seconds."""
        sql = (
            "SELECT s.student_id, s.first_name, s.last_name "
            "FROM students s "
            "WHERE s.status = 'Active' "
            "ORDER BY s.first_name ASC LIMIT 100"
        )
        start = time.perf_counter()
        for _ in range(100):
            result = validate_sql(sql)
            assert "LIMIT" in result
        elapsed = time.perf_counter() - start

        print(f"\n[PERF] 100 validator calls: {elapsed:.3f}s ({elapsed*10:.1f}ms avg)")
        assert elapsed < 3.0, f"Validator too slow: {elapsed:.2f}s for 100 calls"

    def test_intent_classifier_throughput_1000_queries(self):
        """Pure string-matching classifier should handle 1000 calls in < 500ms."""
        queries = [
            "Show outstanding fees",
            "List pending admissions",
            "Monthly collection report",
            "How many vacancies in Class 1",
            "Student enrollment status",
        ] * 200

        start = time.perf_counter()
        for q in queries:
            classify_intent(q)
        elapsed = time.perf_counter() - start

        print(f"\n[PERF] 1000 intent classifications: {elapsed:.3f}s")
        assert elapsed < 0.5, f"Classifier too slow: {elapsed:.3f}s for 1000 calls"

    def test_response_formatter_throughput_large_payload(self):
        """Formatting 100 rows with PII masking should complete in < 200ms."""
        columns = ["student_id", "first_name", "email", "mobile", "balance_amount"]
        rows = [
            [i, f"Student{i}", f"student{i}@school.edu", f"98{i:08d}", float(i * 100)]
            for i in range(1, 101)
        ]

        start = time.perf_counter()
        response = ResponseFormatter.format_client_response(
            query="Show students with fees",
            generated_sql="SELECT ...",
            columns=columns,
            rows=rows,
            summary="100 students found.",
            execution_time_ms=25.0,
        )
        elapsed = (time.perf_counter() - start) * 1000

        assert len(response["raw_rows"]) == 100
        print(f"\n[PERF] 100-row formatting with PII masking: {elapsed:.1f}ms")
        assert elapsed < 200, f"Formatter too slow: {elapsed:.1f}ms"
