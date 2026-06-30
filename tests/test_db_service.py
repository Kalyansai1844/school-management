import pytest
from unittest.mock import MagicMock, patch
from sqlalchemy.exc import OperationalError
from backend.app.core.exceptions import DatabaseExecutionError
from backend.app.services.db_service import DatabaseService, register_semantic_hook


@patch("backend.app.services.db_service.validate_sql")
def test_db_service_validator_bypass_guard(mock_validate_sql):
    """Verify that execute_read_query calls validate_sql to block bypasses."""
    mock_validate_sql.return_value = "SELECT class_id FROM classes LIMIT 100"
    
    mock_session = MagicMock()
    # Mock database result set
    mock_result = MagicMock()
    mock_result.keys.return_value = ["class_id"]
    mock_result.__iter__.return_value = [(1,), (2,)]
    mock_session.execute.return_value = mock_result
    
    columns, rows = DatabaseService.execute_read_query(
        sql="SELECT class_id FROM classes",
        db_session=mock_session
    )
    
    # Assert that the validator was invoked on the query
    mock_validate_sql.assert_called_once_with("SELECT class_id FROM classes")
    assert columns == ["class_id"]
    assert rows == [[1.0], [2.0]]


@patch("backend.app.services.db_service.validate_sql")
def test_db_service_timeout_setting(mock_validate_sql):
    """Verify that database query execution configures session max_execution_time."""
    mock_validate_sql.return_value = "SELECT class_id FROM classes LIMIT 100"
    mock_session = MagicMock()
    
    # Mock calls
    mock_session.execute.return_value = MagicMock()
    
    DatabaseService.execute_read_query(
        sql="SELECT class_id FROM classes",
        db_session=mock_session
    )
    
    # Assert that max_execution_time SET statement was executed
    # Note: first execute call should be the timeout SET command
    mock_session.execute.assert_any_call(text_has_substring("SET max_execution_time"))


@patch("backend.app.services.db_service.validate_sql")
def test_db_service_semantic_hooks(mock_validate_sql):
    """Verify that registered semantic hooks are executed before running the query."""
    mock_validate_sql.return_value = "SELECT class_id FROM classes LIMIT 100"
    mock_session = MagicMock()
    mock_session.execute.return_value = MagicMock()
    
    # Register a test hook — use a real named function so register_semantic_hook
    # can read hook.__name__ (MagicMock() doesn't have __name__ by default).
    mock_hook = MagicMock()
    mock_hook.__name__ = "test_hook"  # Required by register_semantic_hook logger
    register_semantic_hook(mock_hook)
    
    try:
        DatabaseService.execute_read_query(
            sql="SELECT class_id FROM classes",
            db_session=mock_session
        )
        # Verify hook was called with validated SQL and session
        mock_hook.assert_called_once_with("SELECT class_id FROM classes LIMIT 100", mock_session)
    finally:
        # Clear hooks list for other tests
        from backend.app.services.db_service import _SEMANTIC_VALIDATION_HOOKS
        _SEMANTIC_VALIDATION_HOOKS.clear()


@patch("backend.app.services.db_service.validate_sql")
def test_db_service_operational_error(mock_validate_sql):
    """Verify that SQLAlchemy connection errors are caught and re-raised."""
    mock_validate_sql.return_value = "SELECT class_id FROM classes LIMIT 100"
    
    mock_session = MagicMock()
    # Mock execute raising OperationalError
    mock_session.execute.side_effect = OperationalError("statement", {}, Exception("Connection refused"))
    
    with pytest.raises(DatabaseExecutionError) as exc_info:
        DatabaseService.execute_read_query(
            sql="SELECT class_id FROM classes",
            db_session=mock_session
        )
        
    assert "Connection refused" in str(exc_info.value)


# Helper matching text query contents
def text_has_substring(substring):
    class TextMatcher:
        def __eq__(self, other):
            return hasattr(other, "text") and substring in other.text
    return TextMatcher()
