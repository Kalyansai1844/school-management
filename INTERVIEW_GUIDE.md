# INTERVIEW_GUIDE.md
## AI School Fee Management Assistant — Technical Interview Guide

*For the developer to use when presenting this project in technical interviews.*

---

## Project Pitch (30 seconds)

> "I built a production-grade AI assistant for school fee management that lets administrators ask natural language questions and get instant answers from their MySQL database — no SQL knowledge required. It uses GPT-4o-mini with a 7-step SQL security validator, self-healing correction, schema pruning for cost optimization, and 106 automated tests. The full system runs in Docker with GitHub Actions CI."

---

## Common Interview Questions & Expert Answers

---

### Architecture

**Q: Walk me through the architecture.**

> The system has two services: a FastAPI backend and a Streamlit frontend, containerized with Docker. The backend follows a clean pipeline: intent classification → schema pruning → prompt construction → LLM call → SQL validation → database execution → summarization. Each step is its own module with a single responsibility. The ChatService orchestrates the pipeline and owns conversation history and caching.

**Q: Why FastAPI instead of Flask or Django?**

> FastAPI gives us automatic OpenAPI documentation, native async support for future work, Pydantic v2 for type-safe configuration with SecretStr for secrets, and dependency injection via `Depends()` for per-request database session management. Flask would require more boilerplate; Django is too heavy for an API-only service.

**Q: How do you prevent the ChatService from being a memory leak?**

> I converted it from per-request instantiation to a module-level singleton. Every request was previously destroying and rebuilding the OpenAI HTTP connection pool — that's a file descriptor leak and ~50ms of unnecessary cold-start latency. The singleton is created once when the module is first imported and reused for the process lifetime.

---

### AI / LLM Engineering

**Q: How do you prevent LLM hallucinations in SQL output?**

> Three layers:
> 1. **Prompt design:** temperature=0.0 makes output deterministic; the system prompt explicitly says "Output ONLY raw SQL, no markdown, no explanation."
> 2. **Schema validation:** the 7-step validator checks every table and column reference against the actual database schema. A hallucinated table raises SQLValidationError before any DB call.
> 3. **Self-healing:** if validation fails, the error message is injected back into a correction prompt, giving the LLM a second chance with explicit feedback about what was wrong.

**Q: How do you optimize LLM costs?**

> Four techniques:
> 1. **Stable prompt prefix** — system messages are identical across similar requests, so OpenAI's prompt caching kicks in, cutting token costs by ~50%.
> 2. **Schema pruning** — instead of sending all 21 tables, I classify the user's intent and only send 3-5 relevant tables. That's ~60% fewer tokens per request.
> 3. **Result truncation** — max 20 rows are sent to the LLM for summarization. Remaining rows are counted and mentioned but not transmitted.
> 4. **Cheaper model** — gpt-4o-mini is ~15x cheaper than gpt-4 and produces excellent SQL for structured databases.

**Q: Explain your prompt engineering approach.**

> I use a four-layer message structure. The first two layers are system messages containing rules and schema — these rarely change and are cached by OpenAI. The third layer injects conversation history for multi-turn context. The fourth layer is the user's actual query. This ordering ensures maximum cache hit rate for the expensive prefix, while the fast-changing query is at the end.

**Q: What is self-healing SQL and why did you build it?**

> When the LLM generates SQL with a hallucinated table or column name, the validator catches it and raises a SQLValidationError. Instead of returning a raw error to the user, the system feeds the error message and the original query back to the LLM in a "correction prompt" asking it to fix the specific problem. This succeeds in roughly 80% of cases. It means the user never sees validation errors for hallucination failures — they just get the right answer.

---

### Security

**Q: How do you prevent SQL injection?**

> Seven-step validation pipeline:
> 1. Comment stripping — removes `--` and `/* */` to prevent bypass
> 2. Keyword regex — blocks INSERT, DROP, SLEEP, BENCHMARK etc. with word-boundary matching
> 3. Stacked query detection — splits on `;`, rejects multi-statement input
> 4. AST parsing — sqlglot produces a typed expression tree
> 5. Top-level type check — only SELECT, UNION, EXPLAIN are accepted
> 6. AST walk — blocks mutating operations, system schemas, dangerous functions
> 7. Semantic validation — every table and column must exist in the real schema
>
> This is defence in depth. Even if the LLM is compromised and generates `DROP TABLE users`, it never reaches the database.

**Q: A bug you found in your own code — how did you handle it?**

> During the production audit, I found that the API key comparison in `deps.py` was comparing a raw `str` against a Pydantic `SecretStr` object. Python's `!=` operator on different types always returns `True`, so every API key was rejected with HTTP 401. The fix was one line: `.get_secret_value()` to extract the raw string. I also wrote a regression test for it so it can never silently break again.

**Q: Why is SLEEP in your FORBIDDEN_KEYWORDS list?**

> SLEEP is a time-based blind SQL injection technique. An attacker who can control a SQL query could write `WHERE 1=1 AND SLEEP(5)` to cause a 5-second delay, which confirms whether SQL injection is possible and can be used to extract data one bit at a time. We block it at the keyword level (regex) AND at the AST function level — belt and suspenders.

---

### Database & Performance

**Q: How do you handle large result sets without running out of memory?**

> SQLAlchemy's `yield_per()` for streaming. Instead of fetching all rows into memory at once, `yield_per(500)` fetches 500 rows at a time as a generator. This gives O(1) memory usage regardless of how many rows the query returns.

**Q: What is your database connection pool configuration?**

> Pool size of 20 with max overflow of 10 (30 total connections), 3600s pool recycle to prevent MySQL's 8-hour idle disconnect, 10s pool timeout (fail fast under load rather than queue indefinitely), and `pool_pre_ping=True` which tests connections before use and silently discards stale ones.

**Q: How do you prevent slow queries from blocking the system?**

> `SET max_execution_time = 5000` is executed per database session before running any query. This is a MySQL-level timeout — if the query takes more than 5 seconds, MySQL kills it and returns an error, which the service catches as a `DatabaseExecutionError` and feeds into the self-healing loop.

---

### Testing

**Q: How did you test an AI system that calls external APIs?**

> All LLM calls are mocked using `unittest.mock.patch` with `side_effect` lists. For example, `side_effect=[completion("SELECT ..."), completion("Summary text")]` gives the test exact control over what each LLM call returns, in sequence. This makes tests deterministic and runnable without an OpenAI API key or internet connection. The same approach applies to database calls — mock sessions return predefined rows.

**Q: How do you test the self-healing logic?**

> I mock the LLM call sequence as: first call returns bad SQL (hallucinated table), second call returns corrected SQL. The test verifies that:
> 1. The first SQL is blocked by validate_sql
> 2. The correction loop fires (second LLM call happens)
> 3. The corrected SQL passes validation
> 4. The result is returned successfully
>
> The mock `side_effect` list controls all of this deterministically.

**Q: How do you avoid database calls in tests?**

> I added a `conftest.py` fixture with `autouse=True` that uses `monkeypatch.setattr` to inject a static schema dict into the `sql_validator._schema_cache` module-level variable before each test. This means `validate_sql()` uses the injected schema for table/column checks instead of trying to connect to MySQL. After each test, the fixture restores `_schema_cache` to `None`.

---

### Production & DevOps

**Q: What are the three health endpoints and why are they different?**

> Following Kubernetes conventions:
> - `/live` — liveness probe. Returns 200 if the process is alive. Does NOT check external dependencies. Kubernetes restarts the container if this fails. A DB failure should not restart the process — it might be temporary.
> - `/ready` — readiness probe. Returns 200 only if the database is reachable. Returns 503 otherwise. Kubernetes removes the instance from the load balancer until it recovers. This is the right response to a DB failure.
> - `/health` — combined status for humans and dashboards. Shows DB status, uptime, version, environment.

**Q: What changed in your Docker setup?**

> Three things:
> 1. Non-root user (UID 1001) — running as root in a container gives attackers kernel access if they escape. Every Dockerfile now creates and uses a dedicated `appuser`.
> 2. `HEALTHCHECK` directive — Docker (and Compose) can now automatically detect if the container is unhealthy and restart it.
> 3. `.dockerignore` — the `.env` file was previously being sent to the Docker build context. This could have been copied into the image. The `.dockerignore` ensures secrets never enter the build.

**Q: What would you change if you needed to scale to 10 users simultaneously?**

> The current system handles this comfortably. The connection pool supports 30 concurrent database connections. The bottleneck is LLM latency (1-2 seconds per request). For 10 concurrent users, you'd need at most 2 uvicorn workers (already configured). The in-memory rate limiter and cache would need Redis if you add a second node.

**Q: What's your CI/CD pipeline?**

> GitHub Actions with 5 stages: (1) Ruff linting + format check, (2) pytest with coverage report to Codecov, (3) Docker build validation with GHA layer caching, (4) Bandit SAST security scan + Safety dependency CVE check on main branch, (5) Docker Hub publish on version tags. Concurrent runs of the same workflow are automatically cancelled.

---

## Challenging Questions (Senior Level)

**Q: Why not use LangChain or LlamaIndex for this?**

> For this use case — single domain, fixed schema, deterministic SQL generation — a framework like LangChain adds complexity without benefit. The prompts, validation logic, and self-healing are domain-specific enough that they would require heavy customization of any off-the-shelf chain anyway. The custom pipeline is 500 lines, fully tested, and fully understood. LangChain would have been more lines of code with an abstraction layer on top.

**Q: How would you add multi-school tenancy?**

> At the API key level: each school's API key encodes a `school_id` claim (either as a JWT or a lookup in a `school_keys` table). The `school_id` is threaded through to `get_pruned_schema(domain, school_id=...)` and injected as a WHERE clause constraint in the SQL generation prompt: "Always filter results to school_id = {school_id}." The validator adds a schema-level check ensuring every query references the school_id column.

**Q: The in-memory cache doesn't work across multiple uvicorn workers. How would you fix it?**

> Replace `_result_cache` dict with `redis.Redis` or `redis.asyncio.Redis`. The cache key format stays the same (normalized query string). TTL is set on the Redis key, not managed in Python. The rate limiter's deque is replaced with Redis' ZADD/ZRANGEBYSCORE pattern for the sliding window — store timestamps as sorted set scores, remove entries older than the window with ZREMRANGEBYSCORE, count with ZCARD. All atomically with a Lua script if needed.

**Q: What's the biggest risk in production today?**

> The in-memory rate limiter. If an attacker sends 61+ requests per minute from a single IP across different uvicorn workers, each worker maintains its own counter and none of them see the full picture. At 2 workers, the real limit is 120 req/min per IP. The fix is Redis-backed rate limiting, but that adds infrastructure dependency. For a single-school, single-node deployment (the current target), this is acceptable.

---

## Project Numbers to Know

| Metric | Value |
|--------|-------|
| Test count | 106 |
| Pass rate | 100% |
| E2E test scenarios | 15 |
| SQL validation steps | 7 |
| FORBIDDEN_KEYWORDS | 20 |
| Tables in database | 21 |
| Schema pruning reduction | ~60% tokens |
| Prompt caching savings | ~50% token cost |
| LLM temperature | 0.0 (deterministic) |
| DB connection pool | 20 + 10 overflow |
| Query timeout | 5 seconds |
| LLM timeout | 15 seconds |
| LLM retries | 3 (exponential backoff) |
| Rate limit | 60 req/min per IP |
| Cache TTL | 5 minutes |
| Schema cache TTL | 1 hour |
| History window | 10 turns |
| Max rows to LLM | 20 |
| Max rows to client | 100 (LIMIT) |
| Bugs fixed in audit | 6 |
| CI pipeline stages | 5 |
