# AI School Assistant: Technical Walkthrough

This document provides an in-depth architectural and code-level walkthrough of the AI School Assistant v1.0. It is intended for software engineers, DevOps personnel, and technical architects inheriting or extending the codebase.

---

## 1. System Architecture Overview

The system follows a modular, pipeline-oriented design pattern. The backend is built with FastAPI (Python 3.12) and uses SQLAlchemy for database interaction. The AI engine is decoupled into specific responsibility layers to maximize security, token efficiency, and testability.

**The Pipeline Flow**:
`User Input` → `FastAPI Endpoint` → `chat_service.py` (Orchestrator) → `schema_loader.py` (Pruning) → `prompts.py` (Assembly) → `llm_agent.py` (Generation) → `sql_validator.py` (AST Check) → `db_service.py` (Execution) → `response_formatter.py` (JSON Formatting) → `llm_agent.py` (Summarization) → `User`.

---

## 2. Module Responsibilities

### `backend/app/services/chat_service.py`
**Responsibility**: The central orchestrator. 
- **Request Flow**: It receives the natural language query and coordinates the entire lifecycle.
- **Intent Routing**: Implements a keyword-based signal voting mechanism (`classify_intent`) to map the user's query to a predefined `BusinessDomain` (e.g., `FEES_AND_PAYMENTS`, `VACANCIES`).
- **Memory Management**: Maintains a bounded, in-memory conversation history (last 3 turns) keyed by session ID, allowing users to ask follow-up questions.
- **Caching**: Implements a TTL-based LRU cache to instantly return results for duplicate queries without hitting the LLM.

### `backend/app/services/schema_loader.py`
**Responsibility**: Dynamic database reflection and context optimization.
- **AI Pipeline**: Injecting the entire DDL schema of a massive database into an LLM prompt is expensive and causes hallucination. This module uses SQLAlchemy's reflection API to read the live database schema.
- **Minification**: It strips out noisy data (defaults, nullability, constraints) and outputs a highly compressed `name:type` format.
- **Pruning**: Using the `BusinessDomain` identified by the `chat_service`, it filters the schema to include *only* the tables relevant to the query (including automatically resolving Foreign Key dependencies).

### `backend/app/services/prompts.py`
**Responsibility**: Pure prompt assembly.
- **Separation of Concerns**: This module contains no business logic. It simply combines the `USER_QUERY`, `MINIFIED_SCHEMA`, and `FEW_SHOT_EXAMPLES` into the rigid instruction formats required by OpenAI.
- **Caching Optimization**: The system prompt and schema are placed at the *top* of the message array to maximize OpenAI Prompt Caching hits, reducing costs by 50%.

### `backend/app/services/llm_agent.py`
**Responsibility**: The gateway to external AI providers.
- **AI Pipeline**: Handles the actual network requests to OpenAI or Azure OpenAI using the official SDK.
- **Resilience**: Implements timeouts, retry logic, and fallback handling for rate limits (`429`) and server errors (`502`).
- **Telemetry**: Extracts token usage metrics (Prompt/Completion) from the API response for cost tracking.

### `backend/app/services/sql_validator.py`
**Responsibility**: Cryptographic-style safety validation.
- **SQL Validation**: Regular expressions are not enough to stop SQL injection. This module uses `sqlglot` to parse the LLM's generated string into an Abstract Syntax Tree (AST).
- **Enforcement**: It mathematically traverses the AST to ensure that every top-level and nested statement is exclusively a `SELECT` operation. If it detects `DROP`, `UPDATE`, `INSERT`, `ALTER`, or `DELETE`, it raises a `SQLValidationError` before the query ever touches the database.
- **Schema Validation**: Ensures the tables queried actually exist in the approved schema.

### `backend/app/services/db_service.py`
**Responsibility**: Secure database execution.
- **Execution**: Takes the validated SQL and runs it through the SQLAlchemy connection pool using `text()`.
- **Read-Only**: Designed to execute purely read-oriented commands, returning a tuple of `(Columns, Rows)`.

### `backend/app/services/response_formatter.py`
**Responsibility**: Data transformation.
- **Formatting**: LLMs struggle to read massive JSON arrays. This module converts the raw database row objects into a compressed, token-efficient JSON string.
- **Safety**: Automatically truncates result sets (e.g., to 100 rows) before passing them to the summarization LLM to prevent Context Window overflow.

---

## 3. The Self-Healing Mechanism

One of the most advanced features of the AI School Assistant is its ability to fix its own mistakes autonomously.

**The Workflow**:
1. The LLM generates a SQL query.
2. The `sql_validator` and `db_service` attempt to dry-run or execute it.
3. If the database throws a syntax error (e.g., hallucinated column name `student_amount` instead of `balance_amount`), a `DatabaseExecutionError` is caught in `chat_service.py`.
4. Instead of showing the error to the user, the system builds a "Correction Prompt":
   * *"Your previous query failed. Here is the original query, the schema, and the exact MySQL Error: [Error Details]. Return the corrected query."*
5. The LLM processes the error, identifies its mistake, and returns a new query.
6. The new query is re-validated and executed successfully. 

---

## 4. The AI Evaluation Framework (Benchmark)

Testing non-deterministic AI systems requires a specialized approach. We have implemented a complete benchmarking suite that tests the system's accuracy and performance without altering production code.

**Components**:
- `tests/benchmark_dataset.json`: 100 realistic natural-language questions distributed across all business domains, containing the expected SQL and expected database response.
- `tests/benchmark.py`: A specialized test runner that utilizes Python's `unittest.mock`.

**How it Works**:
The benchmark script iterates through the 100 questions. It patches the `LLMAgent` to intercept network calls and the `db_service` to return the mocked dataset. It then measures:
- **Success Rate**: Did the pipeline complete?
- **Accuracy**: Does the generated SQL query the correct tables?
- **Latency**: P95 and Average execution times.
- **Cost**: Total prompt and completion tokens used.

---

## 5. Production Deployment

The system is fully containerized and CI/CD ready.

**Docker Architecture**:
- Uses an unprivileged `appuser` (UID 1001) for security.
- Two-stage Docker builds to minimize image size and eliminate build tools from the final container.

**Security Middleware**:
The FastAPI application is wrapped in production-grade middleware:
1. `SecurityHeadersMiddleware`: Injects HSTS, X-Frame-Options, and Content-Security-Policy headers.
2. `RateLimitMiddleware`: In-memory leaky bucket algorithm limiting endpoints to 50 requests/minute to prevent DDoS and API billing exhaustion.
3. `RequestIDMiddleware`: Injects a UUID into every request and log line for distributed tracing.

**CI/CD (GitHub Actions)**:
Defined in `.github/workflows/ci.yml`. On every push to `main`:
1. Runs `ruff` for linting and formatting.
2. Runs `mypy` for strict type checking.
3. Runs `pytest` with a mandatory 80% coverage threshold.
4. Runs `bandit` for static security analysis (SAST).
5. Checks dependencies against known CVEs using `safety`.
