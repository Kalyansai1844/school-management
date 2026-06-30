# SYSTEM_WORKFLOW.md
## AI School Fee Management Assistant — Complete System Workflow

---

## End-to-End Data Flow Diagram

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  USER                                                                        │
│  "Show students with outstanding fees above 10000"                           │
└──────────────────────────┬───────────────────────────────────────────────────┘
                           │  HTTP POST /api/v1/chat/query
                           │  Headers: X-API-Key, Content-Type, X-Request-ID
                           │  Body:    { "query": "...", "session_id": "abc" }
                           ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  MIDDLEWARE STACK (executed in this order on every request)                  │
│                                                                              │
│  1. RequestIDMiddleware                                                      │
│     - Reads X-Request-ID header or generates new UUID4                      │
│     - Stores in request.state.request_id                                    │
│     - Echoes X-Request-ID on response                                       │
│                                                                              │
│  2. RateLimitMiddleware                                                      │
│     - Extracts real IP from X-Forwarded-For (proxy-aware)                   │
│     - Sliding window: 60 requests per 60 seconds per IP                     │
│     - Health endpoints (/health, /live, /ready) are exempt                  │
│     - Returns 429 + Retry-After header if exceeded                          │
│                                                                              │
│  3. SecurityHeadersMiddleware                                                │
│     - X-Content-Type-Options: nosniff                                       │
│     - X-Frame-Options: DENY                                                 │
│     - X-XSS-Protection: 1; mode=block                                       │
│     - Referrer-Policy: strict-origin-when-cross-origin                      │
│     - Content-Security-Policy: default-src 'none'; frame-ancestors 'none'   │
│     - Strict-Transport-Security (production only): max-age=31536000         │
│                                                                              │
│  4. CORSMiddleware                                                           │
│     - Development: allows http://localhost:8501, http://127.0.0.1:8501      │
│     - Production:  allows http://frontend:8501 only                         │
│     - Methods: POST, GET only                                               │
│     - Headers: Content-Type, X-API-Key, X-Request-ID                       │
└──────────────────────────┬───────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  FastAPI ENDPOINT: POST /api/v1/chat/query                                   │
│                                                                              │
│  verify_api_key(x_api_key: Header)                                           │
│    IF settings.FASTAPI_API_KEY is set:                                       │
│       compare x_api_key == settings.FASTAPI_API_KEY.get_secret_value()       │
│       mismatch → HTTP 401 Unauthorized                                       │
│    ELSE: bypass (open access)                                                │
│                                                                              │
│  db: Session = Depends(get_db)                                               │
│    Opens SQLAlchemy session from connection pool                              │
│    Closed in finally block after response                                    │
│                                                                              │
│  _chat_service.process_user_query(query, db_session, session_id)             │
│    (ChatService is a module-level singleton — created once per process)      │
└──────────────────────────┬───────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  chat_service.process_user_query()                                           │
│                                                                              │
│  ─── STEP 1: Cache lookup ────────────────────────────────────────────────── │
│  cache_key = query.lower().strip()                                           │
│  IF cache_key in _result_cache (5-min TTL):                                  │
│     cached = _result_cache.get(cache_key)                                   │
│     cached["execution_time_ms"] = time_since_function_start                 │
│     return cached  ← exits here (< 1ms)                                     │
│                                                                              │
│  ─── STEP 2: Intent classification ───────────────────────────────────────── │
│  classify_intent(query)                                                      │
│    Scores query against keyword sets per domain                              │
│    Domains: OUTSTANDING_FEES, VACANCIES, ADMISSIONS,                        │
│             COLLECTION_REPORT, FEE_STRUCTURE, ENQUIRIES,                    │
│             PARENTS, STUDENTS, USERS_ROLES, GENERAL                         │
│    Returns: BusinessDomain enum value                                        │
│                                                                              │
│  ─── STEP 3: Conversation history ────────────────────────────────────────── │
│  _get_history(session_id)                                                   │
│    In-memory dict: {session_id: deque(maxlen=10)}                           │
│    Returns: List[{role: str, content: str}]                                  │
│    Empty list if no session_id or first turn                                 │
│                                                                              │
│  ─── STEP 4: Schema context ───────────────────────────────────────────────  │
│  schema_loader.get_pruned_schema(domain)                                     │
│    1. get_engine() → SQLAlchemy reflection → all table names                 │
│    2. Filter by domain → relevant_tables set                                 │
│    3. Reflect columns for each table (LRU-cached 1hr)                       │
│    4. get_minified_schema() → "table(col:type, ...)" string                  │
│    Fallback: FALLBACK_SCHEMA string if DB unreachable                        │
│                                                                              │
│  ─── STEP 5: SQL generation ───────────────────────────────────────────────  │
│  prompts.build_sql_messages(query, schema, history)                          │
│    Layer 1: System rules (SELECT only, no markdown, no explanation)          │
│    Layer 2: Schema context                                                   │
│    Layer 3: Conversation history turns                                       │
│    Layer 4: User query                                                       │
│                                                                              │
│  llm_agent.generate_sql(messages)                                            │
│    Client: OpenAI() or AzureOpenAI() singleton                              │
│    model: gpt-4o-mini | temperature: 0.0 | timeout: 15s                     │
│    Retry: 3x with exponential backoff (tenacity)                             │
│    clean_sql_output(): strip ```sql``` fences, semicolons                   │
│    Log: model, tokens used, latency_ms                                       │
│    Raise: LLMGenerationError if empty or API down                            │
│                                                                              │
│  ─── STEP 6+: Validate + Execute + Self-Heal ─────────────────────────────  │
│                                                                              │
│  def _validate_and_execute(sql):                                             │
│    validated = validate_sql(sql)     ← 7-step pipeline                      │
│    cols, rows = DatabaseService.execute_read_query(validated, db)            │
│    return validated, cols, rows                                              │
│                                                                              │
│  try:                                                                        │
│    executed_sql, columns, rows = _validate_and_execute(generated_sql)       │
│  except (SQLValidationError, DatabaseExecutionError) as first_err:           │
│    # SELF-HEALING LOOP                                                       │
│    correction_messages = build_correction_messages(                          │
│        user_query, generated_sql, error_message, pruned_schema)              │
│    corrected_sql = llm_agent.correct_sql(correction_messages)               │
│    executed_sql, columns, rows = _validate_and_execute(corrected_sql)       │
│    # If still fails → DatabaseExecutionError raised to caller                │
│                                                                              │
│  ─── STEP 7: Summarization ───────────────────────────────────────────────   │
│  format_results_for_llm(columns, rows)                                       │
│    PII masking: email→ ab***@***.com, phone→ ***** XXXX                      │
│    Truncate to 20 rows (rest counted, not sent)                              │
│    Returns: JSON string for LLM context                                      │
│                                                                              │
│  prompts.build_summary_messages(query, sql, results_json)                   │
│  llm_agent.summarize_results(messages)                                       │
│    Rules: use ONLY the data provided, never invent numbers                  │
│    Returns: 1-3 sentence summary                                             │
│                                                                              │
│  ─── STEP 8: Format response ─────────────────────────────────────────────   │
│  format_client_response(query, sql, columns, rows, summary, latency)        │
│    Detects: numeric column → bar chart suggestion                            │
│    Builds: chart_ready_data (list of dicts, not nested list)                │
│    Returns complete payload                                                  │
│                                                                              │
│  ─── STEP 9: Cache + history ─────────────────────────────────────────────   │
│  _result_cache.set(cache_key, result_without_timing)  ← no latency baked in │
│  _update_history(session_id, query, summary)                                 │
│                                                                              │
│  return result  ← with fresh execution_time_ms injected                     │
└──────────────────────────┬───────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│  QueryResponse (HTTP 200)                                                    │
│  {                                                                           │
│    "query": "Show students with outstanding fees above 10000",               │
│    "domain": "outstanding_fees",                                             │
│    "generated_sql": "SELECT s.student_id, s.first_name, sf.balance_amount   │
│                      FROM students s JOIN student_fees sf USING (student_id) │
│                      WHERE sf.balance_amount > 10000 LIMIT 100",            │
│    "columns": ["student_id", "first_name", "balance_amount"],               │
│    "rows": [[1, "Alice", 15000.00], [2, "Bob", 12500.00]],                  │
│    "summary": "2 students have outstanding fees above ₹10,000. Alice owes   │
│                ₹15,000 and Bob owes ₹12,500.",                              │
│    "response_type": "table",                                                 │
│    "visualization": { "suggested": "bar", "x_column": "first_name",         │
│                       "y_column": "balance_amount" },                       │
│    "chart_ready_data": [{"first_name": "Alice", "balance_amount": 15000}],  │
│    "execution_metadata": {                                                   │
│      "model": "gpt-4o-mini",                                                │
│      "total_tokens": 428,                                                   │
│      "db_latency_ms": 18.3                                                  │
│    },                                                                        │
│    "execution_time_ms": 1247.5                                               │
│  }                                                                           │
└──────────────────────────────────────────────────────────────────────────────┘
```

---

## validate_sql() — 7-Step Pipeline

```
Input: "SELECT s.student_id FROM students s WHERE s.balance > 10000 LIMIT 100"

Step 1  Strip comments
        -- and /* */ removed to prevent bypass like: SELECT 1 -- DROP TABLE
        Result: unchanged (no comments)

Step 2  Keyword regex check
        FORBIDDEN_KEYWORDS = { INSERT, UPDATE, DELETE, DROP, ALTER, CREATE,
                                TRUNCATE, RENAME, GRANT, REVOKE, REPLACE,
                                MERGE, EXECUTE, CALL, LOAD, OUTFILE,
                                DUMPFILE, SLEEP, BENCHMARK }
        Regex: \bSLEEP\b matches "SLEEP(5)" but not "sleeping"
        Result: PASS

Step 3  Stacked query check
        Split on ";": only 1 statement
        Result: PASS

Step 4  AST parse (sqlglot, dialect=mysql)
        Produces: Select(from=Table(students, alias=s), where=..., limit=100)
        Result: PASS

Step 5  Top-level type check
        isinstance(expr, (exp.Select, exp.Union, exp.Describe))
        Result: exp.Select → PASS

Step 6  AST walk
        No exp.Drop/Insert/Delete/Update/Alter/Create found
        No system schema (information_schema etc.) found
        No dangerous function (LOAD_FILE, SLEEP etc.) found
        Result: PASS

Step 7  Semantic checks
        CTE names: {} (none)
        Table aliases: {s → students}
        Table check: students ∈ schema_map → PASS
        Column check: student_id ∈ schema_map[students] → PASS
        balance is NOT a column → if found → FAIL (SQLValidationError)
        LIMIT: already present → no injection needed
        Result: PASS (if columns valid)

Output: validated SQL string (with LIMIT auto-injected if missing)
```

---

## Docker Service Dependencies

```
docker-compose up

       health check: GET /health → 200
              ↓
   backend (healthy)
              ↓
   frontend starts (depends_on: condition: service_healthy)
              ↓
   frontend (healthy) → Streamlit UI accessible at :8501
```

---

## Conversation Turn Storage

```
_session_history: Dict[str, deque]
  {
    "session-abc": deque([
      {"role": "user",      "content": "Show outstanding fees"},
      {"role": "assistant", "content": "SELECT ..."},
      {"role": "user",      "content": "Now filter by class 5"},
      {"role": "assistant", "content": "SELECT ... WHERE class = 5"},
    ], maxlen=20)  ← 10 turns × 2 messages (user + assistant)
  }

On each request:
  1. _get_history(session_id) → last N turns as messages list
  2. Injected into build_sql_messages() as context
  3. After successful response: _update_history(session_id, query, summary)
```

---

## Error Response Shapes

| Scenario | HTTP Code | Response |
|----------|-----------|---------|
| Missing/wrong API key | 401 | `{"detail": "Invalid or missing X-API-Key"}` |
| Rate limit exceeded | 429 | `{"error": "rate_limit_exceeded", "retry_after_seconds": N}` |
| Request body invalid | 422 | Pydantic validation error detail |
| SQL injection blocked | 400 | `{"detail": "SQL validation failed: ..."}` |
| LLM API down | 503 | `{"detail": "LLM generation failed: ..."}` |
| DB unreachable | 503 | `{"detail": "Query failed and self-correction could not resolve it"}` |
| Self-healing succeeded | 200 | Normal response (transparent to caller) |
| DB not ready | 503 | `/ready` returns `{"status": "not_ready"}` |
