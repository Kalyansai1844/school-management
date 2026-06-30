"""
schema_loader.py — Schema Intelligence Layer.

Responsibilities:
  1. Reflect the live MySQL schema via SQLAlchemy Inspector.
  2. Compress type strings to minimize LLM tokens.
  3. Strip security-sensitive columns (password_hash, etc.) before any
     schema string reaches the LLM prompt.
  4. Cache the full reflected schema with a configurable TTL.
  5. Expose get_pruned_schema(user_query) — returns only the tables
     relevant to the user's query plus their FK dependencies.
  6. Fall back to a curated static schema when the DB is unreachable.

Architecture alignment:
  - llm_design.md §4: keyword-based table pruning, minified type notation.
  - llm_design.md §9: schema at prompt front for API prompt-cache eligibility.
  - architecture.md §5: schema_loader is a service consumed by llm_agent.py.
"""

import logging
import re
import threading
import time
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

from sqlalchemy import inspect as sa_inspect

from backend.app.db.session import get_engine

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────────────────

# How long (seconds) the reflected schema is considered fresh.
# After this window any call triggers a background re-reflection.
_SCHEMA_CACHE_TTL_SECONDS: int = 3600

# Columns that must NEVER be included in any LLM prompt, regardless of table.
# Extend this list as new sensitive fields are added.
_COLUMN_DENY_LIST: FrozenSet[str] = frozenset(
    {
        "password_hash",
        "password",
        "hashed_password",
        "secret",
        "token",
        "salt",
        "otp",
        "pin",
    }
)

# ── Table Pruning Configuration ───────────────────────────────────────────────
#
# Maps domain keywords (lowercase) to the primary tables they imply.
# get_pruned_schema() expands each primary table by its FK dependencies
# so the LLM always receives a complete join-able subset.
#
# Source: llm_design.md §4, Table Pruning Rules + Supported Business Questions.

_KEYWORD_TABLE_MAP: Dict[str, Set[str]] = {
    # Fees & payments
    "fee": {"student_fees", "fee_structures", "fee_heads"},
    "fees": {"student_fees", "fee_structures", "fee_heads"},
    "paid": {"student_fees", "fee_receipts"},
    "unpaid": {"student_fees"},
    "pending": {"student_fees"},
    "outstanding": {"student_fees"},
    "balance": {"student_fees"},
    "overdue": {"student_fees"},
    "due": {"student_fees"},
    "payment": {"fee_receipts"},
    "receipt": {"fee_receipts"},
    "collection": {"fee_receipts", "master_schools"},
    "revenue": {"fee_receipts", "master_schools"},
    # Students & admissions
    "student": {"students"},
    "students": {"students"},
    "admission": {"admissions", "admission_documents"},
    "admissions": {"admissions", "admission_documents"},
    "enroll": {"student_enrollments"},
    "enrollment": {"student_enrollments"},
    # Classes & sections
    "class": {"classes", "student_enrollments"},
    "classes": {"classes"},
    "section": {"sections"},
    "sections": {"sections"},
    "seat": {"classes", "student_enrollments"},
    "seats": {"classes", "student_enrollments"},
    "vacanc": {"classes", "student_enrollments"},    # matches "vacancy", "vacancies"
    # Schools & branches
    "school": {"master_schools"},
    "branch": {"branches"},
    "branches": {"branches"},
    # Academic year
    "academic": {"academic_years"},
    "year": {"academic_years"},
    # Enquiries / leads
    "enquir": {"enquiries"},                         # matches "enquiry", "enquiries"
    "lead": {"enquiries"},
    "followup": {"enquiries"},
    "follow": {"enquiries"},
    # Parents
    "parent": {"parents", "student_parents"},
    # Users / roles
    "user": {"users", "roles"},
    "role": {"roles", "permissions", "role_permissions"},
    "permission": {"permissions", "role_permissions"},
    # Frequency / structure
    "monthly": {"fee_receipts", "fee_structures"},
    "quarter": {"fee_structures"},
    "yearly": {"fee_structures"},
    "structure": {"fee_structures", "fee_heads"},
    "compare": {"fee_structures", "classes"},
}

# FK dependency graph: for each table, the set of tables it directly references.
# Used to ensure JOINs are always possible in a pruned schema.
_TABLE_FK_DEPS: Dict[str, Set[str]] = {
    "academic_years": {"master_schools"},
    "admissions": set(),
    "admission_documents": {"admissions"},
    "branches": {"master_schools"},
    "classes": {"master_schools"},
    "enquiries": set(),
    "fee_heads": {"master_schools"},
    "fee_receipts": {"master_schools", "students"},
    "fee_structures": {"master_schools", "academic_years", "classes", "fee_heads"},
    "master_schools": set(),
    "parent_student_mapping": set(),
    "parents": set(),
    "permissions": set(),
    "roles": set(),
    "role_permissions": {"roles", "permissions"},
    "sections": {"classes"},
    "students": set(),
    "student_enrollments": {"students", "academic_years", "classes", "sections"},
    "student_fees": {"students", "fee_structures"},
    "student_parents": {"students", "parents"},
    "users": {"master_schools", "roles"},
}

# ── Type Compression ──────────────────────────────────────────────────────────

_TYPE_PARAM_PATTERN = re.compile(r"\([^)]*\)")  # matches "(255)", "(10, 2)", etc.

_TYPE_ALIASES: Dict[str, str] = {
    "tinyint": "int",
    "smallint": "int",
    "mediumint": "int",
    "bigint": "int",
    "float": "decimal",
    "double": "decimal",
    "double precision": "decimal",
    "character varying": "varchar",
    "nvarchar": "varchar",
    "longtext": "text",
    "mediumtext": "text",
    "tinytext": "text",
    "timestamp": "datetime",
    "boolean": "int",
    "bool": "int",
}


def _compress_type(raw_type: str) -> str:
    """
    Strips length/precision from SQL type strings and normalises aliases.
    Examples:
      VARCHAR(255)   → varchar
      DECIMAL(10, 2) → decimal
      TINYINT(1)     → int
      DATETIME       → datetime
    """
    t = _TYPE_PARAM_PATTERN.sub("", raw_type).strip().lower()
    return _TYPE_ALIASES.get(t, t)


# ── Cache State ───────────────────────────────────────────────────────────────

_lock: threading.Lock = threading.Lock()
_cache: Optional[Tuple[str, float]] = None  # (schema_string, populated_at_unix_ts)


# ── Static Fallback Schema ────────────────────────────────────────────────────
#
# Used when the DB is unreachable at startup or during reflection failures.
# IMPORTANT: password_hash and other sensitive columns are intentionally
# omitted from this string — it is injected directly into LLM prompts.

FALLBACK_SCHEMA: str = """\
# DATABASE SCHEMA
academic_years(academic_year_id:int PK, school_id:int FK->master_schools.id, branch_id:int, year_name:varchar, start_date:varchar, end_date:varchar, is_active:int)
admissions(admission_id:int PK, school_id:int, branch_id:int, class_id:int, academic_year_id:int, admission_number:varchar UNIQUE, student_name:varchar, dob:date, gender:enum, mobile_number:varchar, email:varchar, status:enum)
admission_documents(document_id:int PK, admission_id:int, photograph:varchar, birth_certificate:varchar, previous_school_certificate:varchar)
branches(branch_id:int PK, school_id:int, branch_name:varchar, branch_code:varchar UNIQUE, city:varchar, state:varchar, status:int)
classes(class_id:int PK, school_id:int FK->master_schools.id, branch_id:int, class_name:varchar, seats:int, status:int)
enquiries(enquiry_id:int PK, school_id:int, branch_id:int, enquiry_date:varchar, lead_source:enum, status:enum, student_name:varchar, parent_name:varchar, mobile:varchar)
fee_heads(fee_head_id:int PK, school_id:int FK->master_schools.id, branch_id:int, fee_name:varchar, status:int)
fee_receipts(receipt_id:int PK, school_id:int FK->master_schools.id, student_id:int FK->students.student_id, receipt_number:varchar UNIQUE, total_amount:decimal, payment_mode:enum, payment_date:datetime)
fee_structures(fee_structure_id:int PK, school_id:int FK->master_schools.id, branch_id:int, academic_year_id:int FK->academic_years.academic_year_id, class_id:int FK->classes.class_id, fee_head_id:int FK->fee_heads.fee_head_id, amount:decimal, frequency:enum, is_active:int)
master_schools(id:int PK, name:varchar, email:varchar UNIQUE, phone:varchar, school_name:text)
parents(parent_id:int PK, father_name:varchar, mother_name:varchar, mobile:varchar, email:varchar)
parent_student_mapping(id:int PK, parent_id:int, student_id:int)
permissions(permission_id:int PK, module_name:varchar, action_name:varchar)
roles(id:int PK, name:varchar UNIQUE, description:varchar)
role_permissions(role_permission_id:int PK, role_id:int FK->roles.id, permission_id:int FK->permissions.permission_id)
sections(section_id:int PK, class_id:int FK->classes.class_id, school_id:int, section_name:varchar, branch_id:int, status:int)
students(student_id:int PK, admission_id:varchar UNIQUE, first_name:varchar, last_name:varchar, dob:date, gender:enum, blood_group:varchar, status:enum)
student_enrollments(enrollment_id:int PK, student_id:int FK->students.student_id, academic_year_id:int FK->academic_years.academic_year_id, class_id:int FK->classes.class_id, section_id:int FK->sections.section_id, roll_number:varchar, status:enum)
student_fees(student_fee_id:int PK, student_id:int FK->students.student_id, fee_structure_id:int FK->fee_structures.fee_structure_id, due_date:date, amount:decimal, paid_amount:decimal, balance_amount:decimal, status:enum)
student_parents(id:int PK, student_id:int FK->students.student_id, parent_id:int FK->parents.parent_id, school_id:varchar, branch_id:varchar, relationship:enum)
users(user_id:int PK, school_id:int FK->master_schools.id, branch_id:int, role_id:int FK->roles.id, full_name:varchar, email:varchar UNIQUE, mobile:varchar, status:int)\
"""


# ── Internal Reflection ───────────────────────────────────────────────────────


def _reflect_schema() -> str:
    """
    Reflects all tables from the live database and builds a compressed
    minified schema string safe for LLM injection.

    Token optimisations applied:
      - Type parameters stripped (varchar(255) → varchar)
      - Common type aliases normalised (tinyint → int)
      - Sensitive columns removed via COLUMN_DENY_LIST
      - Only name:type[PK|FK->ref] notation — no nullability, defaults, comments
    """
    engine = get_engine()
    inspector = sa_inspect(engine)
    tables = inspector.get_table_names()

    if not tables:
        logger.warning("Schema reflection returned 0 tables. Using fallback schema.")
        return FALLBACK_SCHEMA

    lines: List[str] = ["# DATABASE SCHEMA"]

    for table in tables:
        columns = inspector.get_columns(table)
        pk_data = inspector.get_pk_constraint(table)
        pks: List[str] = pk_data.get("constrained_columns", [])

        # Build FK lookup: local_column → "referred_table.referred_column"
        fk_map: Dict[str, str] = {}
        for fk in inspector.get_foreign_keys(table):
            ref_table = fk.get("referred_table", "")
            ref_cols = fk.get("referred_columns", [])
            ref_col = ref_cols[0] if ref_cols else "id"
            for local_col in fk.get("constrained_columns", []):
                fk_map[local_col] = f"{ref_table}.{ref_col}"

        col_parts: List[str] = []
        for col in columns:
            name: str = col.get("name", "")

            # Strip sensitive columns — they must never reach the LLM prompt
            if name.lower() in _COLUMN_DENY_LIST:
                continue

            raw_type: str = str(col.get("type", "varchar"))
            c_type = _compress_type(raw_type)

            if name in pks:
                suffix = " PK"
            elif name in fk_map:
                suffix = f" FK->{fk_map[name]}"
            else:
                suffix = ""

            col_parts.append(f"{name}:{c_type}{suffix}")

        lines.append(f"{table}({', '.join(col_parts)})")

    return "\n".join(lines)


# ── Public API ────────────────────────────────────────────────────────────────


def get_minified_schema(force_refresh: bool = False) -> str:
    """
    Returns the full compressed schema string for all tables.

    Thread-safe. Caches the result for SCHEMA_CACHE_TTL_SECONDS (default 1h).
    Falls back to FALLBACK_SCHEMA on any DB connectivity failure.

    Args:
        force_refresh: If True, bypasses TTL and re-reflects immediately.

    Returns:
        A minified schema string ready for LLM prompt injection.
    """
    global _cache

    now = time.monotonic()

    with _lock:
        if not force_refresh and _cache is not None:
            schema_str, populated_at = _cache
            age_seconds = now - populated_at
            if age_seconds < _SCHEMA_CACHE_TTL_SECONDS:
                return schema_str
            # TTL expired — fall through to re-reflect
            logger.info(
                "Schema cache TTL expired after %.0fs. Re-reflecting schema.",
                age_seconds,
            )

        try:
            schema_str = _reflect_schema()
            _cache = (schema_str, now)
            logger.info(
                "Schema cache populated. Tables reflected: %d",
                schema_str.count("\n"),  # one table per line after the header
            )
            return schema_str

        except Exception:
            logger.exception(
                "Dynamic schema reflection failed. Falling back to pre-defined schema."
            )
            # Do NOT update _cache — next call will retry reflection
            return FALLBACK_SCHEMA


def get_pruned_schema(user_query: str, hint_tables: Optional[List[str]] = None) -> str:
    """
    Returns a schema string containing ONLY the tables relevant to the
    user's query, plus their FK dependency tables.

    Two operating modes:

    1. hint_tables provided (preferred):
       The caller (chat_service.py) has already classified intent and passes
       the domain's primary tables directly. Keyword scanning is skipped.
       This avoids scanning the same query twice and keeps schema_loader
       unaware of business domain semantics.

    2. hint_tables=None (fallback):
       Keyword-based scan of user_query is used to select primary tables.
       Safe fallback when called without prior intent classification.

    In both modes, FK dependencies are expanded to ensure complete join paths.

    Args:
        user_query: The raw natural language question from the user.
        hint_tables: Optional list of primary table names from chat_service
                     intent classification. When provided, keyword scan is skipped.

    Returns:
        A compressed, pruned schema string for LLM prompt injection.
    """
    full_schema = get_minified_schema()

    # ── Mode 1: Caller provided hint tables from intent classification ────────
    if hint_tables:
        selected_tables: Set[str] = set(hint_tables)
    else:
        # ── Mode 2: Keyword-based fallback scan ───────────────────────────────
        tokens = re.findall(r"[a-z]+", user_query.lower())
        selected_tables = set()

        for token in tokens:
            # Exact match
            if token in _KEYWORD_TABLE_MAP:
                selected_tables |= _KEYWORD_TABLE_MAP[token]
                continue
            # Prefix match for plural/conjugated forms (e.g. "vacanc" → "vacancy")
            for keyword, tables in _KEYWORD_TABLE_MAP.items():
                if len(keyword) >= 5 and token.startswith(keyword):
                    selected_tables |= tables

    if not selected_tables:
        # No tables selected — return full schema (safe fallback)
        logger.debug(
            "No tables selected for query %r. Returning full schema.", user_query
        )
        return full_schema

    # Expand with FK dependencies (one level — prevents broken JOIN paths)
    expanded: Set[str] = set(selected_tables)
    for table in list(selected_tables):
        expanded |= _TABLE_FK_DEPS.get(table, set())

    # Filter full schema lines to the expanded table set
    lines = full_schema.splitlines()
    header = lines[0]  # "# DATABASE SCHEMA"
    pruned_lines = [header]
    for line in lines[1:]:
        table_name = line.split("(")[0]
        if table_name in expanded:
            pruned_lines.append(line)

    pruned_schema = "\n".join(pruned_lines)

    logger.debug(
        "Pruned schema: query=%r hint=%s expanded_tables=%s",
        user_query,
        hint_tables,
        sorted(expanded),
    )

    return pruned_schema


def invalidate_cache() -> None:
    """
    Explicitly clears the schema cache.
    Call after Alembic migrations or manual DDL changes to force re-reflection
    on the next get_minified_schema() / get_pruned_schema() call.
    """
    global _cache
    with _lock:
        _cache = None
    logger.info("Schema cache invalidated.")
