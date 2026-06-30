import pytest
from backend.app.services.response_formatter import ResponseFormatter, mask_confidential_value, format_localization_value


def test_mask_confidential_value():
    """Verify that PII fields (email, phone, mobile) are masked."""
    # Test emails
    assert mask_confidential_value("email", "john.doe@example.com") == "j******e@example.com"
    assert mask_confidential_value("parent_email", "ab@test.com") == "a*@test.com"
    
    # Test phone numbers — mask all but last 4 digits of stripped digit string
    # "1234567890" → 10 digits → "******7890"
    assert mask_confidential_value("mobile", "1234567890") == "******7890"
    # "+1-555-019-2834" strips to "15550192834" → 11 digits → "*******2834"
    assert mask_confidential_value("phone_number", "+1-555-019-2834") == "*******2834"
    
    # Non-sensitive fields remain unchanged
    assert mask_confidential_value("first_name", "John") == "John"


def test_format_localization_value():
    """Verify that currencies and dates are formatted properly."""
    # Test currency formatting
    assert format_localization_value("amount", 1250) == "$1,250.00"
    assert format_localization_value("balance_amount", 50.5) == "$50.50"
    assert format_localization_value("paid_amount", 0) == "$0.00"
    
    # Test date formatting (e.g. ISO date representation)
    assert format_localization_value("payment_date", "2026-06-26T12:00:00") == "June 26, 2026"
    assert format_localization_value("due_date", "2026-12-31") == "December 31, 2026"
    
    # Non-formatted fields remain unchanged
    assert format_localization_value("class_name", "Class 1") == "Class 1"


def test_format_results_for_llm():
    """Verify JSON structure and row truncation for LLM prompt context."""
    columns = ["student_id", "first_name", "mobile"]
    rows = [
        [1, "Alice", "1234567890"],
        [2, "Bob", "9876543210"],
        [3, "Charlie", "5555555555"],
        [4, "David", "4444444444"],
        [5, "Eve", "3333333333"],
        [6, "Frank", "2222222222"]
    ]
    
    formatted_json = ResponseFormatter.format_results_for_llm(columns, rows, max_rows=5)
    import json
    data = json.loads(formatted_json)
    
    assert "records" in data
    assert len(data["records"]) == 5  # Truncated to 5 rows
    assert data["total_record_count"] == 6
    assert "Showing first 5 of 6 total records" in data["message"]
    # Verify that masking was applied to LLM prompt context
    assert data["records"][0]["mobile"] == "******7890"


def test_format_client_response_table():
    """Verify rich client response payload structure for a simple table."""
    # Use all-string values so no numeric column is detected — ensures
    # response_type is 'table' not 'chart' (chart requires num + cat cols).
    columns = ["admission_number", "student_name", "status"]
    rows = [
        ["ADM001", "Alice", "Active"],
        ["ADM002", "Bob", "Inactive"]
    ]
    
    response = ResponseFormatter.format_client_response(
        query="List admissions",
        generated_sql="SELECT admission_number, student_name, status FROM admissions",
        columns=columns,
        rows=rows,
        summary="Here is the list of admissions.",
        execution_time_ms=15.5
    )

    assert response["query"] == "List admissions"
    assert response["response_type"] == "table"
    assert response["raw_rows"] == rows
    assert response["formatted_rows"] == rows
    assert response["visualization"]["suggested"] == "none"  # No numerical column for chart
    assert response["execution_metadata"]["db_latency_ms"] == 15.5


def test_format_client_response_chart():
    """Verify charting suggest layout selection."""
    columns = ["class_name", "seats_count"]
    rows = [
        ["Class 1", 30],
        ["Class 2", 35]
    ]
    
    response = ResponseFormatter.format_client_response(
        query="Compare seats",
        generated_sql="SELECT class_name, seats FROM classes",
        columns=columns,
        rows=rows,
        summary="Here is the comparison.",
        execution_time_ms=10.0,
        llm_metadata={"model_name": "gpt-4o-mini", "tokens": {"total": 150}}
    )
    
    assert response["response_type"] == "chart"
    assert response["visualization"]["suggested"] == "bar"  # Categorical + Numerical suggests bar chart
    assert len(response["visualization"]["chart_ready_data"]) == 2
    assert response["visualization"]["chart_ready_data"][0]["class_name"] == "Class 1"
    assert response["visualization"]["chart_ready_data"][0]["seats_count"] == 30
    assert response["execution_metadata"]["model_name"] == "gpt-4o-mini"
