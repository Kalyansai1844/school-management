# FUTURE_IMPROVEMENTS.md
## AI School Fee Management Assistant — Roadmap

---

## Priority 1 — High Impact, Low Effort (Next Sprint)

### 1.1 Redis-Backed Cache & Rate Limiter
**Why:** The current in-memory cache and rate limiter do not coordinate across multiple uvicorn workers or multiple server instances. Under horizontal scaling, cache hit rate drops and rate limits become per-process.

**Implementation:**
```python
# Replace _result_cache dict with:
import redis
r = redis.Redis(host="redis", decode_responses=True)
r.setex(cache_key, 300, json.dumps(result))  # TTL = 5 min

# Replace RateLimitMiddleware deque with:
pipe = r.pipeline()
pipe.zadd(f"rate:{ip}", {now: now})
pipe.zremrangebyscore(f"rate:{ip}", 0, now - 60)
pipe.zcard(f"rate:{ip}")
pipe.expire(f"rate:{ip}", 60)
_, _, count, _ = pipe.execute()
```

**Effort:** 2-3 days | **Impact:** Enables horizontal scaling

---

### 1.2 Structured JSON Logging
**Why:** Current logging uses `logging.basicConfig()` with plain text format. Production deployments (AWS CloudWatch, Datadog, Loki) require structured JSON for log aggregation, alerting, and dashboards.

**Implementation:**
```python
# pip install python-json-logger
from pythonjsonlogger import jsonlogger

handler = logging.StreamHandler()
handler.setFormatter(jsonlogger.JsonFormatter(
    fmt="%(asctime)s %(name)s %(levelname)s %(message)s %(request_id)s"
))
logging.root.addHandler(handler)
```

**Effort:** 1 day | **Impact:** Enables log-based monitoring and alerting

---

### 1.3 Alembic Database Migrations
**Why:** Currently, schema changes must be applied manually via raw SQL. Alembic tracks schema version, generates migration scripts, and supports rollback — essential for team development.

**Implementation:**
```bash
pip install alembic
alembic init migrations
# Edit migrations/env.py to use settings.DATABASE_URL
alembic revision --autogenerate -m "initial schema"
alembic upgrade head
```

**Effort:** 1 day | **Impact:** Safe schema evolution, team-friendly development

---

### 1.4 Plotly Charts in Frontend
**Why:** The backend already returns `chart_ready_data` and `visualization.suggested` in every response. The frontend currently ignores this and only shows DataFrames. Rendering charts would dramatically improve the user experience.

**Implementation:**
```python
# In frontend/main.py
import plotly.express as px

if resp.get("response_type") == "table" and resp.get("visualization", {}).get("suggested") == "bar":
    fig = px.bar(
        resp["chart_ready_data"],
        x=resp["visualization"]["x_column"],
        y=resp["visualization"]["y_column"],
    )
    st.plotly_chart(fig, use_container_width=True)
```

**Effort:** 0.5 days | **Impact:** Major UX improvement, demo-ready charts

---

### 1.5 Schema Auto-Refresh Endpoint
**Why:** When a school admin adds a new table or column, the 1-hour LRU cache means the AI doesn't see it until TTL expires. An admin endpoint to trigger immediate refresh avoids this.

**Implementation:**
```python
# backend/app/api/v1/endpoints/admin.py
@router.post("/refresh-schema", dependencies=[Depends(verify_admin_key)])
def refresh_schema():
    get_pruned_schema.cache_clear()
    invalidate_validator_cache()
    return {"status": "schema cache cleared"}
```

**Effort:** 2 hours | **Impact:** Operational flexibility

---

## Priority 2 — High Impact, Medium Effort (Next Quarter)

### 2.1 Multi-School Tenant Isolation
**Why:** The current system assumes a single school's database. Real deployments typically serve multiple schools (SaaS model), each needing data isolation.

**Architecture:**
- API key → JWT claim containing `school_id` and `branch_id`
- Schema pruning filtered by school: `WHERE school_id = {claim.school_id}`
- SQL prompt injection: "Always include `WHERE school_id = {school_id}` in all queries"
- Validator: enforce `school_id` column presence in all generated SQL
- Per-school cache namespacing: `cache_key = f"{school_id}:{query}"`

**Effort:** 1 week | **Impact:** SaaS-ready product

---

### 2.2 Async Database Execution
**Why:** SQLAlchemy sync calls block uvicorn's event loop. Under high concurrency, multiple blocking DB calls exhaust the thread pool. Async execution with asyncpg is significantly more efficient.

**Implementation:**
```python
# Replace: create_engine() with:
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
engine = create_async_engine("mysql+aiomysql://...", ...)

# Replace: execute_read_query() with:
async def execute_read_query(sql: str, session: AsyncSession):
    result = await session.execute(text(sql))
    return result.keys(), result.fetchall()
```

**Effort:** 3-4 days | **Impact:** 3-5x concurrency improvement

---

### 2.3 Streaming LLM Responses
**Why:** For long summaries, the user currently waits for the full response before anything appears. Streaming (Server-Sent Events) shows tokens as they arrive, dramatically improving perceived latency.

**Implementation:**
```python
# FastAPI SSE endpoint
from fastapi.responses import StreamingResponse

async def stream_summary(messages):
    stream = await client.chat.completions.create(
        model=settings.LLM_MODEL,
        messages=messages,
        stream=True,
    )
    async for chunk in stream:
        if chunk.choices[0].delta.content:
            yield f"data: {chunk.choices[0].delta.content}\n\n"

@router.post("/chat/stream")
async def stream_query(request: QueryRequest):
    return StreamingResponse(stream_summary(messages), media_type="text/event-stream")
```

**Effort:** 2-3 days | **Impact:** Perceived latency improvement of 1-2 seconds

---

### 2.4 Distributed Tracing (OpenTelemetry)
**Why:** When a request fails, the current logs show individual component errors but no end-to-end trace. OpenTelemetry propagates trace_id across the LLM call, DB execution, and formatter so you can reconstruct the exact sequence of events for any failed request.

**Implementation:**
```python
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor

FastAPIInstrumentor.instrument_app(app)
SQLAlchemyInstrumentor().instrument(engine=get_engine())
```

**Effort:** 2 days | **Impact:** Dramatically faster debugging of production issues

---

### 2.5 Prometheus Metrics Endpoint
**Why:** No metrics are currently exported. Adding `/metrics` enables Grafana dashboards for request rate, LLM latency, token usage, cache hit rate, and error rate.

**Implementation:**
```python
from prometheus_client import Counter, Histogram, make_asgi_app

REQUEST_COUNT = Counter("ai_requests_total", "Total requests", ["domain", "status"])
LLM_LATENCY  = Histogram("llm_latency_seconds", "LLM response time")
CACHE_HITS   = Counter("cache_hits_total", "Cache hit count")

# Mount at /metrics
metrics_app = make_asgi_app()
app.mount("/metrics", metrics_app)
```

**Effort:** 1 day | **Impact:** Full observability stack (Prometheus + Grafana)

---

## Priority 3 — Nice to Have (Future Roadmap)

### 3.1 Multi-Model Provider Support
Add support for Google Gemini, Anthropic Claude, and local Ollama models via a provider abstraction layer. Enables cost comparison, fallback, and A/B testing.

### 3.2 Question Suggestions
After each response, generate 2-3 follow-up question suggestions based on the result. Reduces the cognitive load of formulating the next question.

### 3.3 Export to Excel / PDF
Add an export button that converts query results to Excel or PDF for finance reports and audit submissions.

### 3.4 Admin Dashboard
A separate admin view showing: most common questions, cache hit rate, average response time, query history, and cost estimates — without requiring direct database access.

### 3.5 Voice Input
Integrate browser Web Speech API for voice-to-text input. Particularly useful for mobile devices.

### 3.6 Scheduled Reports
Allow administrators to schedule recurring questions (e.g., "Monthly collection summary every 1st of the month") that run automatically and send results via email.

### 3.7 Query Approval Workflow
For queries touching sensitive tables (e.g., `users`), add an approval step where a principal must approve the query before it runs. Results are stored for compliance.

### 3.8 Testcontainers Integration Tests
Replace mock DB sessions in tests with Testcontainers (MySQL docker container) for true integration testing against a live database. Eliminates mock fidelity risk.

---

## Technical Debt (Low Priority)

| Item | Risk | Fix |
|------|------|-----|
| In-memory session history lost on restart | Low (dev deployment) | Redis persistence |
| `get_engine()` uses `@lru_cache` — tight coupling with tests | Low (tests clear cache) | Proper DI container |
| No Alembic — manual migrations | Medium if schema evolves | Alembic setup (Priority 1.3) |
| `allow_origins` not configurable via env var | Low | Add `ALLOWED_ORIGINS` to config |
| Rate limit constants not in config.py | Very Low | Move to Settings |

---

## Not In Scope (Intentional Constraints)

These are not bugs or missing features — they are deliberate architectural decisions:

| Non-Scope Item | Rationale |
|---------------|-----------|
| Write operations (INSERT/UPDATE/DELETE) | Read-only is a safety guarantee, not a limitation |
| Multi-LLM A/B testing | Out of scope for v1 |
| Real-time event streaming from DB | Not required for fee management queries |
| User authentication system | Out of scope — handled by school's existing auth |
| Mobile app | Out of scope — Streamlit is browser-based |
