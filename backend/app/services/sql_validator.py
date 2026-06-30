import logging
import re
from typing import Any, Dict, List, Optional, Set
import sqlglot
from sqlglot import exp

from backend.app.core.exceptions import SQLValidationError
from backend.app.services.schema_loader import get_minified_schema

logger = logging.getLogger(__name__)

# Core keywords that must never appear in LLM-generated SQL
FORBIDDEN_KEYWORDS = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE",
    "TRUNCATE", "RENAME", "GRANT", "REVOKE", "REPLACE", "MERGE",
    "EXECUTE", "CALL", "LOAD", "OUTFILE", "DUMPFILE",
    # Time-based and resource-exhaustion attacks—caught here as a belt-and-suspenders
    # check in addition to the AST function walk below.
    "SLEEP", "BENCHMARK",
}

# Large database tables prone to full table scans
LARGE_TABLES = {"students", "student_enrollments", "student_fees", "fee_receipts", "admissions"}

# Databases and catalogs blocked from access
FORBIDDEN_SCHEMAS = {"information_schema", "mysql", "performance_schema", "sys"}

# Dangerous functions used in injection/time-based attacks
FORBIDDEN_FUNCTIONS = {"SLEEP", "BENCHMARK", "SYSTEM", "LOAD_FILE"}


def get_valid_schema() -> Dict[str, Set[str]]:
    """
    Parses the current minified schema to build a valid table-to-columns mapping.
    Cached at module level — schema changes require process restart or
    explicit cache invalidation via schema_loader.invalidate_cache().
    """
    schema_str = get_minified_schema()
    schema_map = {}

    for line in schema_str.splitlines():
        if not line or line.startswith("#"):
            continue

        # Matches format: table_name(col1:type, col2:type...)
        match = re.match(r"^(\w+)\((.*)\)$", line.strip())
        if match:
            table_name = match.group(1).lower()
            columns_str = match.group(2)
            columns = set()
            for col_part in columns_str.split(","):
                col_name = col_part.split(":")[0].strip().lower()
                if col_name:
                    columns.add(col_name)
            schema_map[table_name] = columns

    return schema_map


# Module-level schema cache: rebuilt whenever get_minified_schema() TTL expires.
# Avoids re-parsing the schema string on every SQL validation call.
_schema_cache: Optional[Dict[str, Set[str]]] = None


def _get_cached_valid_schema() -> Dict[str, Set[str]]:
    """Returns schema_map, rebuilding from get_minified_schema() on first call."""
    global _schema_cache
    if _schema_cache is None:
        _schema_cache = get_valid_schema()
    return _schema_cache


def invalidate_validator_cache() -> None:
    """Call after schema_loader.invalidate_cache() to force re-parse."""
    global _schema_cache
    _schema_cache = None


def validate_sql(sql_query: str) -> str:
    """
    Validates a SQL query string to ensure it is syntactically valid MySQL,
    strictly read-only (SELECT only), schema-conforming, and optimized.
    
    Returns a normalized, clean SQL query string.
    Raises SQLValidationError if safety or syntax checks fail.
    """
    if not sql_query or not sql_query.strip():
        raise SQLValidationError("SQL query is empty or contains only whitespace.")

    cleaned_query = sql_query.strip()

    # 1. Block comments
    if "--" in cleaned_query or "#" in cleaned_query or "/*" in cleaned_query:
        raise SQLValidationError("SQL comments are strictly forbidden to prevent injection attacks.")

    # 2. Case-insensitive regex word boundary check for mutating commands
    query_upper = cleaned_query.upper()
    for keyword in FORBIDDEN_KEYWORDS:
        if re.search(rf"\b{keyword}\b", query_upper):
            raise SQLValidationError(
                f"SQL validation failed: Unsafe keyword '{keyword}' detected. Only SELECT operations are allowed."
            )

    # 3. Stacked queries check (prevent multi-statements)
    if ";" in cleaned_query:
        parts = [p.strip() for p in cleaned_query.split(";") if p.strip()]
        if len(parts) > 1:
            raise SQLValidationError("Multiple statements detected. Only a single SELECT statement is allowed.")

    # 4. AST Parsing
    try:
        expressions = sqlglot.parse(cleaned_query, read="mysql")
    except Exception as e:
        logger.warning(f"AST Parsing error for query '{cleaned_query}': {e}")
        raise SQLValidationError(f"SQL Syntax Error: The query is not syntactically correct. Details: {e}")

    if not expressions:
        raise SQLValidationError("SQL Syntax Error: No valid SQL expression could be parsed.")

    schema_map = _get_cached_valid_schema()

    validated_expressions = []

    for expr in expressions:
        if expr is None:
            continue

        # 5. Top-level statement check.
        # sqlglot parses `EXPLAIN SELECT ...` as exp.Describe (not exp.Command),
        # so we must accept exp.Describe here and recurse into its inner SELECT.
        is_explain_node = isinstance(expr, exp.Describe)
        is_explain_command = (
            isinstance(expr, exp.Command)
            and expr.this.upper() in ("EXPLAIN", "DESCRIBE", "DESC")
        )

        if (
            not isinstance(expr, (exp.Select, exp.Union))
            and not is_explain_node
            and not is_explain_command
        ):
            raise SQLValidationError(
                f"SQL validation failed: Statement must be a SELECT or UNION. Detected: {type(expr).__name__}"
            )

        # Handle EXPLAIN/DESCRIBE: validate the inner SELECT and prepend EXPLAIN
        if is_explain_node:
            inner_select = expr.this  # The SELECT node inside EXPLAIN
            if inner_select is None:
                raise SQLValidationError("EXPLAIN statement has no inner SELECT.")
            validated_inner = validate_sql(inner_select.sql(dialect="mysql"))
            return f"EXPLAIN {validated_inner.rstrip(';')}"

        if is_explain_command:
            inner_sql = expr.expression.this if expr.expression else ""
            validated_inner = validate_sql(inner_sql)
            return f"EXPLAIN {validated_inner.rstrip(';')}"

        # 6. Walk AST for mutating nodes, catalogs, and functions
        for node in expr.walk():
            # Block mutating nodes
            if isinstance(node, (exp.Drop, exp.Insert, exp.Delete, exp.Update, exp.Alter, exp.Create)):
                raise SQLValidationError(
                    f"SQL validation failed: Operation '{type(node).__name__}' is forbidden in read-only mode."
                )

            # Block nested command nodes
            if isinstance(node, exp.Command) and node is not expr:
                raise SQLValidationError(
                    f"SQL validation failed: Command '{node.this}' is forbidden."
                )

            # Block system schemas & catalog access
            if isinstance(node, exp.Table):
                db_name = node.db.lower() if node.db else ""
                table_name = node.name.lower()
                
                if db_name in FORBIDDEN_SCHEMAS:
                    raise SQLValidationError(f"Access to database/schema '{db_name}' is strictly forbidden.")
                if any(table_name.startswith(f"{sys_s}.") for sys_s in FORBIDDEN_SCHEMAS):
                    raise SQLValidationError("Access to system catalog tables is strictly forbidden.")

            # Block dangerous functions.
            # IMPORTANT: for exp.Anonymous (user-defined / unrecognised functions),
            # sql_name() returns 'ANONYMOUS' — NOT the actual function name.
            # Must use node.name (or node.this) to get the real name.
            if isinstance(node, exp.Anonymous):
                func_name = (node.name or node.this or "").upper()
                if func_name in FORBIDDEN_FUNCTIONS:
                    raise SQLValidationError(f"Execution of dangerous function '{func_name}' is forbidden.")
            elif isinstance(node, exp.Func):
                func_name = node.sql_name().upper()
                if func_name in FORBIDDEN_FUNCTIONS:
                    raise SQLValidationError(f"Execution of dangerous function '{func_name}' is forbidden.")

        # 7. Semantic and Schema checks
        # Resolve all CTEs (Common Table Expressions)
        cte_names = {cte.alias.lower() for cte in expr.find_all(exp.CTE) if cte.alias}
        
        # Track tables and aliases in this query context
        tables_in_query: Dict[str, str] = {}  # alias -> table_name
        for table_node in expr.find_all(exp.Table):
            t_name = table_node.name.lower()
            if t_name in cte_names:
                continue
            
            if t_name not in schema_map:
                raise SQLValidationError(f"Table '{t_name}' does not exist in the database schema.")
            
            alias = table_node.alias.lower() if table_node.alias else t_name
            tables_in_query[alias] = t_name

        # Extract SELECT list aliases to avoid false column mismatches
        select_aliases = set()
        for select_node in expr.find_all(exp.Select):
            for projection in select_node.expressions:
                if isinstance(projection, exp.Alias):
                    select_aliases.add(projection.alias.lower())

        # Validate columns
        for col_node in expr.find_all(exp.Column):
            col_name = col_node.name.lower()
            # If the column name represents a SELECT alias, it is valid
            if col_name in select_aliases:
                continue
                
            qualifier = col_node.text("table").lower()
            
            if qualifier:
                if qualifier in cte_names:
                    continue
                if qualifier not in tables_in_query:
                    raise SQLValidationError(f"Table alias/qualifier '{qualifier}' is not defined in the query.")
                
                target_table = tables_in_query[qualifier]
                if col_name not in schema_map[target_table]:
                    raise SQLValidationError(f"Column '{col_name}' does not exist in table '{target_table}'.")
            else:
                # Unqualified column — verify it exists in at least one referenced table
                found = False
                for target_table in tables_in_query.values():
                    if col_name in schema_map[target_table]:
                        found = True
                        break
                if not found and tables_in_query:
                    raise SQLValidationError(f"Column '{col_name}' does not exist in any of the referenced tables.")

        # 8. GROUP BY correctness
        for select_node in expr.find_all(exp.Select):
            if select_node.args.get("group"):
                group_columns = {col.name.lower() for col in select_node.args["group"].find_all(exp.Column)}
                for projection in select_node.expressions:
                    # Skip check if projection contains aggregate function
                    is_aggregated = False
                    for node in projection.walk():
                        if isinstance(node, (exp.Sum, exp.Count, exp.Avg, exp.Max, exp.Min)):
                            is_aggregated = True
                            break
                    if not is_aggregated:
                        for col in projection.find_all(exp.Column):
                            col_name = col.name.lower()
                            if col_name not in group_columns:
                                raise SQLValidationError(
                                    f"GROUP BY correctness check failed: Column '{col_name}' in SELECT list is not "
                                    f"aggregated and is missing from the GROUP BY clause."
                                )

        # 9. Performance optimization checks
        # Block SELECT *
        for select_node in expr.find_all(exp.Select):
            for projection in select_node.expressions:
                if isinstance(projection, exp.Star) or any(isinstance(n, exp.Star) for n in projection.walk()):
                    raise SQLValidationError(
                        "Performance Policy Violation: 'SELECT *' is not allowed. Please specify required column names."
                    )

        # Block Cross Joins
        for join in expr.find_all(exp.Join):
            if not join.args.get("on") and not join.args.get("using") and join.args.get("method") != "CROSS":
                raise SQLValidationError("Expensive join detected: JOIN lacks an ON or USING condition.")

        # Block full table scans on large tables (queries on large tables with no WHERE filter and no LIMIT)
        has_where = any(expr.find_all(exp.Where))
        has_limit = any(expr.find_all(exp.Limit))
        
        referenced_large_tables = set(tables_in_query.values()) & LARGE_TABLES
        if referenced_large_tables and not has_where and not has_limit:
            raise SQLValidationError(
                f"Performance Policy Violation: Full table scan detected on large table(s): {referenced_large_tables}. "
                f"Please add a WHERE clause filter or a LIMIT clause."
            )

        # 10. Auto-append LIMIT 100 if no LIMIT is defined
        if not has_limit:
            if isinstance(expr, exp.Select):
                expr = expr.limit(100)
            elif isinstance(expr, exp.Union):
                expr.set("limit", exp.Limit(expression=exp.Literal.number(100)))

        validated_expressions.append(expr)

    # Return MySQL-compliant normalized query string
    return "; ".join(e.sql(dialect="mysql") for e in validated_expressions)
