import pytest
from backend.app.core.exceptions import SQLValidationError
from backend.app.services.sql_validator import validate_sql


def test_valid_select_query():
    """Verify that valid SELECT queries pass validation and auto-append LIMIT."""
    query = "SELECT class_id, class_name, seats FROM classes WHERE status = 1"
    expected = "SELECT class_id, class_name, seats FROM classes WHERE status = 1 LIMIT 100"
    assert validate_sql(query) == expected


def test_valid_union_query():
    """Verify that UNION statements are accepted and auto-append LIMIT."""
    query = "SELECT name FROM master_schools UNION SELECT father_name FROM parents"
    expected = "SELECT name FROM master_schools UNION SELECT father_name FROM parents LIMIT 100"
    assert validate_sql(query) == expected


def test_explain_query():
    """Verify that EXPLAIN SELECT statements are accepted."""
    query = "EXPLAIN SELECT class_id, class_name FROM classes"
    expected = "EXPLAIN SELECT class_id, class_name FROM classes LIMIT 100"
    assert validate_sql(query) == expected


def test_empty_query():
    """Verify that empty or spacing-only queries raise errors."""
    with pytest.raises(SQLValidationError):
        validate_sql("")
    with pytest.raises(SQLValidationError):
        validate_sql("   ")


def test_stacked_multi_statement_queries():
    """Verify that multiple statement executions are blocked."""
    query = "SELECT class_id FROM classes; DROP TABLE classes;"
    with pytest.raises(SQLValidationError):
        validate_sql(query)


@pytest.mark.parametrize("keyword", [
    "DROP", "INSERT", "UPDATE", "DELETE", "ALTER", "CREATE", 
    "TRUNCATE", "RENAME", "GRANT", "REVOKE", "REPLACE", "MERGE"
])
def test_mutating_keywords(keyword):
    """Verify that mutating operations are blocked."""
    query1 = f"{keyword} TABLE users"
    query2 = f"SELECT class_id FROM classes; {keyword} students;"
    
    with pytest.raises(SQLValidationError):
        validate_sql(query1)
    with pytest.raises(SQLValidationError):
        validate_sql(query2)


def test_syntax_error():
    """Verify that invalid SQL grammar is rejected."""
    query = "SELECT FROM WHERE SELECT SELECT"
    with pytest.raises(SQLValidationError):
        validate_sql(query)


def test_sql_comments_blocked():
    """Verify that comments are strictly blocked."""
    queries = [
        "SELECT class_id FROM classes -- comment",
        "SELECT class_id FROM classes # comment",
        "SELECT class_id FROM classes /* comment */"
    ]
    for q in queries:
        with pytest.raises(SQLValidationError) as exc:
            validate_sql(q)
        assert "comments are strictly forbidden" in str(exc.value)


def test_system_schemas_blocked():
    """Verify that system schemas and catalogs are blocked."""
    queries = [
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM mysql.user",
        "SELECT * FROM performance_schema.events"
    ]
    for q in queries:
        with pytest.raises(SQLValidationError):
            validate_sql(q)


def test_dangerous_functions_blocked():
    """Verify that time-based or file-based functions are blocked."""
    queries = [
        "SELECT sleep(5)",
        "SELECT benchmark(1000000, encode('hello', 'goodbye'))",
        "SELECT load_file('/etc/passwd')"
    ]
    for q in queries:
        with pytest.raises(SQLValidationError) as exc:
            validate_sql(q)
        assert (
            "dangerous function" in str(exc.value)
            or "Unsafe keyword" in str(exc.value)  # SLEEP/BENCHMARK caught at keyword layer
        )


def test_select_star_blocked():
    """Verify that SELECT * is blocked to force column selection."""
    query = "SELECT * FROM classes"
    with pytest.raises(SQLValidationError) as exc:
        validate_sql(query)
    assert "SELECT *" in str(exc.value)


def test_nonexistent_table_blocked():
    """Verify that queries referencing non-existent tables are blocked."""
    query = "SELECT col FROM nonexistent_table"
    with pytest.raises(SQLValidationError) as exc:
        validate_sql(query)
    assert "does not exist in the database schema" in str(exc.value)


def test_nonexistent_column_blocked():
    """Verify that queries referencing non-existent columns are blocked."""
    query = "SELECT fake_col FROM classes"
    with pytest.raises(SQLValidationError) as exc:
        validate_sql(query)
    assert "does not exist" in str(exc.value)


def test_expensive_joins_blocked():
    """Verify that cross joins without ON or USING conditions are blocked."""
    query = "SELECT c.class_name, s.section_name FROM classes c JOIN sections s"
    with pytest.raises(SQLValidationError) as exc:
        validate_sql(query)
    assert "Expensive join detected" in str(exc.value)


def test_group_by_correctness():
    """Verify that non-aggregated columns in SELECT must be in GROUP BY."""
    query = "SELECT c.class_name, c.seats, COUNT(se.enrollment_id) FROM classes c LEFT JOIN student_enrollments se ON c.class_id = se.class_id GROUP BY c.class_name"
    with pytest.raises(SQLValidationError) as exc:
        validate_sql(query)
    assert "GROUP BY correctness check failed" in str(exc.value)
