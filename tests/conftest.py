"""
conftest.py — Shared pytest fixtures for all test modules.

Injects the static test schema into sql_validator._schema_cache for all tests
so that validate_sql() works without a live MySQL connection.
"""

import pytest
from typing import Dict, Set

from backend.app.services import sql_validator as _sql_validator_module

# Static test schema matching the FALLBACK_SCHEMA tables/columns exactly.
_TEST_SCHEMA: Dict[str, Set[str]] = {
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
def inject_test_schema(monkeypatch):
    """
    Inject the static test schema into the sql_validator module-level cache
    for every test. This prevents validate_sql() from trying to connect to MySQL.
    The cache is reset to None after each test so tests don't interfere.
    """
    monkeypatch.setattr(_sql_validator_module, "_schema_cache", _TEST_SCHEMA)
    yield
    monkeypatch.setattr(_sql_validator_module, "_schema_cache", None)
