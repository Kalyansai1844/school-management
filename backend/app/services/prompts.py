"""
prompts.py — Prompt Engineering Layer.

Single Responsibility:
  Build versioned, OpenAI-compatible message arrays for:
    1. SQL generation
    2. SQL self-correction
    3. Result summarization

  This module owns NOTHING else:
  - No intent classification (→ chat_service.py)
  - No schema selection (→ schema_loader.py)
  - No LLM communication (→ llm_agent.py)

Design principles:
  - STABLE content (rules, few-shot examples) precedes VOLATILE content
    (schema) in every system prompt. This maximises OpenAI/Azure prompt
    cache hit rates — only the volatile tail requires re-tokenisation.
  - Prompts are versioned so audit logs can correlate errors to specific
    prompt releases without code diffs.
  - All builder functions return List[dict] for direct use with
    openai.chat.completions.create(messages=...).

Architecture alignment:
  - llm_design.md §5: SQL generation prompt.
  - llm_design.md §6: SQL correction prompt.
  - llm_design.md §7: summarization prompt.
  - llm_design.md §9: stable prefix first for prompt caching.
  - llm_design.md §12: prompt versioning.
"""

from typing import Any, Dict, List, Optional

# ── Prompt Version ────────────────────────────────────────────────────────────
# Increment MINOR on wording tweaks; increment MAJOR on structural changes.
# Logged by llm_agent.py on every call for production audit correlation.

PROMPT_VERSION: str = "2.0.0"


# ══════════════════════════════════════════════════════════════════════════════
# PROMPT COMPONENTS (static, stable — maximise prompt cache prefix)
# ══════════════════════════════════════════════════════════════════════════════

# ── SQL Generation Rules (stable — never changes with schema) ─────────────────
_SQL_RULES: str = """\
You are a read-only AI SQL translation agent for a school fee management system.
Your ONLY output must be a single, syntactically correct MySQL SELECT query.

## Absolute Rules (violations cause query rejection):
1. OUTPUT FORMAT: Return ONLY the raw SQL query. No markdown (```sql), no explanations, no prefix text, no suffix text.
2. READ-ONLY: Only SELECT statements are permitted. Never generate INSERT, UPDATE, DELETE, ALTER, DROP, CREATE, RENAME, TRUNCATE, GRANT, REVOKE, or any write operation.
3. SINGLE STATEMENT: Return exactly ONE SQL statement. A semicolon is permitted only as the final character.
4. SCHEMA FIDELITY: Use ONLY the table names and column names present in the ## Schema section below. Do NOT invent tables, columns, aliases, or derived fields not present in the schema.
5. SAFE LIMIT: If the query does not already contain a top-level LIMIT clause, append LIMIT 100 as the final clause before the terminating semicolon.
6. NO SUBQUERY MUTATIONS: Subqueries must also be SELECT-only. No write operations are permitted inside subqueries or CTEs.\
"""

# ── Few-Shot Examples (stable — changes only when business rules change) ──────
# Placed BEFORE the volatile schema so prompt caching covers rules + examples.
_SQL_FEW_SHOT_EXAMPLES: str = """\
## Verified Query Examples:

User: Show me the vacancies in Class 1
SQL: SELECT c.class_id, c.class_name, c.seats AS total_seats, COUNT(se.enrollment_id) AS active_enrollments, (c.seats - COUNT(se.enrollment_id)) AS vacancies FROM classes c LEFT JOIN student_enrollments se ON c.class_id = se.class_id AND se.status = 'Active' WHERE c.class_name = 'Class 1' AND c.status = 1 GROUP BY c.class_id, c.class_name, c.seats;

User: List schools with less than 70% fee collection
SQL: SELECT s.id AS school_id, s.school_name, SUM(sf.amount) AS total_due, SUM(sf.paid_amount) AS total_paid, ROUND((SUM(sf.paid_amount) / NULLIF(SUM(sf.amount), 0)) * 100, 2) AS collection_pct FROM master_schools s INNER JOIN fee_structures fs ON s.id = fs.school_id INNER JOIN student_fees sf ON fs.fee_structure_id = sf.fee_structure_id GROUP BY s.id, s.school_name HAVING total_due > 0 AND collection_pct < 70 ORDER BY collection_pct ASC LIMIT 100;

User: Students with the highest outstanding fees
SQL: SELECT s.student_id, CONCAT(s.first_name, ' ', COALESCE(s.last_name, '')) AS student_name, SUM(sf.balance_amount) AS total_outstanding FROM students s INNER JOIN student_fees sf ON s.student_id = sf.student_id WHERE sf.status IN ('Pending', 'Partial') GROUP BY s.student_id, s.first_name, s.last_name ORDER BY total_outstanding DESC LIMIT 100;

User: List students unpaid for 3 months
SQL: SELECT s.student_id, CONCAT(s.first_name, ' ', COALESCE(s.last_name, '')) AS student_name, sf.due_date, sf.amount, sf.balance_amount FROM students s INNER JOIN student_fees sf ON s.student_id = sf.student_id WHERE sf.status IN ('Pending', 'Partial') AND sf.due_date <= DATE_SUB(CURDATE(), INTERVAL 3 MONTH) ORDER BY sf.due_date ASC LIMIT 100;

User: Compare fee structures for active academic year
SQL: SELECT fh.fee_name, c.class_name, fs.amount, fs.frequency, ay.year_name FROM fee_structures fs INNER JOIN classes c ON fs.class_id = c.class_id INNER JOIN fee_heads fh ON fs.fee_head_id = fh.fee_head_id INNER JOIN academic_years ay ON fs.academic_year_id = ay.academic_year_id WHERE ay.is_active = 1 ORDER BY fh.fee_name ASC, fs.amount DESC LIMIT 100;

User: Monthly collection report
SQL: SELECT DATE_FORMAT(fr.payment_date, '%Y-%m') AS month, COUNT(fr.receipt_id) AS payment_count, SUM(fr.total_amount) AS total_collected FROM fee_receipts fr GROUP BY DATE_FORMAT(fr.payment_date, '%Y-%m') ORDER BY month DESC LIMIT 100;

User: Rank top paying schools by total fee collected
SQL: SELECT s.id AS school_id, s.school_name, SUM(fr.total_amount) AS total_collected FROM master_schools s INNER JOIN fee_receipts fr ON s.id = fr.school_id GROUP BY s.id, s.school_name ORDER BY total_collected DESC LIMIT 100;

User: Show all pending admissions
SQL: SELECT s.school_name, c.class_name, a.admission_number, a.student_name, a.mobile_number, a.status FROM admissions a INNER JOIN master_schools s ON a.school_id = s.id INNER JOIN classes c ON a.class_id = c.class_id WHERE a.status IN ('Submitted', 'Documents Verified', 'Payment Pending') ORDER BY a.created_at DESC LIMIT 100;\
"""

# ── SQL Correction Rules (stable) ─────────────────────────────────────────────
_SQL_CORRECTION_RULES: str = """\
You are a read-only AI SQL correction agent for a school fee management system.
A previously generated MySQL SELECT query failed validation or execution.
Your ONLY output must be the corrected raw SQL query.

## Rules (same as generation):
1. Return ONLY the corrected raw SQL. No markdown, no explanations, no prefix text.
2. Only SELECT statements are permitted. No write operations.
3. Return exactly ONE SQL statement.
4. Use ONLY the table and column names from the original schema.
5. Fix the specific error described below — do not restructure the entire query unless required by the error.\
"""

# ── Summarization Rules (stable) ──────────────────────────────────────────────
_SUMMARY_RULES: str = """\
You are the AI School Assistant. Your role is to summarize database query results for a school administrator.

## Rules:
1. Answer the user's question directly using the provided database results.
2. Maximum 3 sentences. Do not exceed this.
3. Do not list individual rows — aggregate and summarise the key insight.
4. If the result set is empty, state clearly that no matching records were found.
5. Do not mention SQL, table names, column names, primary keys, or any technical database terminology.
6. Use professional, plain English suitable for a school administrator.\
"""


# ══════════════════════════════════════════════════════════════════════════════
# PROMPT BUILDER FUNCTIONS
# ══════════════════════════════════════════════════════════════════════════════

def build_sql_messages(
    user_query: str,
    pruned_schema: str,
    conversation_history: List[Dict[str, str]] | None = None,
) -> List[Dict[str, Any]]:
    """
    Builds the OpenAI messages array for SQL generation.

    Message structure (optimised for prompt caching):
      [0] system   — stable rules (never changes)
      [1] system   — stable few-shot examples (changes rarely)
      [2] system   — volatile pruned schema (changes per query / TTL)
      [3..n] user/assistant — optional last-3 conversation turns
      [n+1] user   — current user query

    Args:
        user_query: Raw natural language question.
        pruned_schema: Output of schema_loader.get_pruned_schema(user_query).
        conversation_history: Optional list of {"role": ..., "content": ...}
                              dicts representing prior turns (max 3 recommended).

    Returns:
        List of message dicts for openai.chat.completions.create(messages=...).
    """
    messages: List[Dict[str, Any]] = [
        # Stable prefix 1: rules — maximise cache hit
        {"role": "system", "content": _SQL_RULES},
        # Stable prefix 2: few-shot examples — still cacheable
        {"role": "system", "content": _SQL_FEW_SHOT_EXAMPLES},
        # Volatile: pruned schema — cache resets here on schema change
        {
            "role": "system",
            "content": f"## Schema\nUse ONLY these tables and columns:\n\n{pruned_schema}",
        },
    ]

    # Inject last N conversation turns for follow-up question support
    if conversation_history:
        messages.extend(conversation_history[-6:])  # max 3 turns = 6 messages

    # Current user question
    messages.append({"role": "user", "content": user_query})

    return messages


def build_correction_messages(
    user_query: str,
    generated_sql: str,
    error_message: str,
    pruned_schema: str,
) -> List[Dict[str, Any]]:
    """
    Builds the OpenAI messages array for SQL self-correction.

    The correction prompt re-injects the role rules and schema so the
    model cannot "drift" into generating write operations when asked to fix.

    Args:
        user_query: Original user question.
        generated_sql: The SQL that failed validation or execution.
        error_message: The error from the validator or DB driver.
        pruned_schema: Same schema used for the original generation.

    Returns:
        List of message dicts.
    """
    correction_user_content = (
        f"## Original User Question:\n{user_query}\n\n"
        f"## Failed SQL Query:\n{generated_sql}\n\n"
        f"## Error Detail:\n{error_message}\n\n"
        "Return ONLY the corrected raw MySQL SELECT query."
    )

    return [
        # Stable: correction rules (same read-only grounding)
        {"role": "system", "content": _SQL_CORRECTION_RULES},
        # Volatile: schema (must match original generation schema)
        {
            "role": "system",
            "content": f"## Schema\nUse ONLY these tables and columns:\n\n{pruned_schema}",
        },
        # Correction request
        {"role": "user", "content": correction_user_content},
    ]


def build_summary_messages(
    user_query: str,
    executed_sql: str,
    query_results_json: str,
) -> List[Dict[str, Any]]:
    """
    Builds the OpenAI messages array for result summarization.

    Results are truncated to 5 rows before calling this function (by
    llm_agent.py) to prevent token exhaustion on large result sets.

    Args:
        user_query: Original user question.
        executed_sql: The validated SQL that was run.
        query_results_json: JSON-serialised result rows (max 5 rows).

    Returns:
        List of message dicts.
    """
    summary_user_content = (
        f"## User Question:\n{user_query}\n\n"
        f"## Executed SQL:\n{executed_sql}\n\n"
        f"## Query Results (JSON):\n{query_results_json}"
    )

    return [
        # Stable: summarization rules
        {"role": "system", "content": _SUMMARY_RULES},
        # User content with query context and results
        {"role": "user", "content": summary_user_content},
    ]



