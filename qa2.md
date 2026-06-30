## SQL Validation & Security
36. **Q: Why is regular expression validation insufficient for securing generated SQL queries?**
    **A:** Regular expressions analyze text patterns, not logical structure. A malicious user could easily bypass a regex checking for the word `DROP` by embedding it in string literals, comments, or using obfuscated SQL syntax (e.g., `SELECT 'DROP TABLE students'`). Only a full Abstract Syntax Tree (AST) parser understands the semantic execution intent.

37. **Q: What is `sqlglot` and why did we choose it?**
    **A:** `sqlglot` is a pure-Python SQL parser and transpiler. We chose it because it can accurately parse complex MySQL queries into a traversable Abstract Syntax Tree without needing an active database connection, allowing us to validate query safety in memory before hitting the database.

38. **Q: Explain how our AST validation guarantees read-only execution.**
    **A:** Our `validate_sql` function traverses every node in the `sqlglot` AST. It enforces that the root node is a `Select` expression. It then recursively checks all subqueries, CTEs, and nested expressions, strictly prohibiting AST node types associated with mutation (e.g., `Insert`, `Update`, `Delete`, `Drop`, `Alter`, `Commit`).

39. **Q: How do we prevent the LLM from querying internal metadata tables (like `information_schema`)?**
    **A:** During AST validation, we extract all table names referenced in the query using `node.find_all(exp.Table)`. We intersect this list against a hardcoded whitelist of approved business tables. If a query attempts to read `information_schema` or `mysql.user`, the validator immediately raises a `SQLValidationError`.

40. **Q: What happens if a valid SQL query attempts to retrieve sensitive columns (like passwords)?**
    **A:** At the schema reflection layer (`schema_loader.py`), sensitive columns (e.g., `password_hash`, `salt`, `encryption_key`) are explicitly stripped from the DDL sent to the LLM. Furthermore, even if the LLM guesses the column name, the database user assigned to the application connection pool can be restricted from selecting those specific columns at the MySQL privilege level.

41. **Q: What is the purpose of the "dry run" with `EXPLAIN` in `sql_validator.py`?**
    **A:** While the AST parser validates structure and safety, it cannot know if the table or column names actually exist in the live database. Running `EXPLAIN {query}` forces MySQL to validate the query plan and schema alignment without actually executing or returning the data. If a column is hallucinated, `EXPLAIN` throws an error instantly, which we catch to trigger our self-healing loop.

42. **Q: How does the Self-Healing mechanism work?**
    **A:** When `validate_sql` or the database throws an execution error, the orchestrator catches it. It packages the original user question, the failed SQL, and the exact database error string into a new "Correction Prompt." It sends this back to the LLM, effectively telling it: "Your code threw this error. Fix it." The LLM returns a corrected query which is then re-validated.

43. **Q: What is a "Hallucination" in the context of Text-to-SQL?**
    **A:** A hallucination occurs when the LLM invents tables, columns, or relationships that do not exist in the database (e.g., querying `student_address` when the schema only has `city` and `state`). Our pipeline defends against this via schema pruning, prompt injection, and the `EXPLAIN` dry run.

44. **Q: Why don't we just grant the database user `SELECT` only privileges and skip the Python AST validation?**
    **A:** Defense in depth. While a read-only database user is critical, relying solely on the database means malicious queries still consume connection pool resources, trigger database-level alerting noise, and waste bandwidth. AST validation drops malicious queries at the application layer with zero database impact.

## System Design & Architecture
45. **Q: Explain the "Orchestrator Pattern" used in `chat_service.py`.**
    **A:** The orchestrator acts as the central coordinator for the pipeline. Instead of components calling each other directly (tight coupling), each component (Schema Loader, Prompter, LLM Agent, Validator, Database) has a single responsibility. The Orchestrator calls them in a strict sequence, making the system highly testable and modular.

46. **Q: What is the benefit of dynamic "Schema Pruning"?**
    **A:** Large ERP databases have hundreds of tables. Sending all of them to the LLM consumes massive amounts of context window tokens, increases latency, and confuses the model. Pruning uses keyword intent matching to select only the 3-5 tables relevant to the user's question, resulting in faster, cheaper, and more accurate SQL generation.

47. **Q: Why did we implement conversation memory for only the last 3 turns?**
    **A:** Infinite conversation memory leads to token bloat and context degradation (the LLM "forgets" the current task). By storing only the last 3 user questions and natural language summaries (and omitting the raw SQL and database rows), we provide enough context for simple follow-up questions without breaking prompt constraints or incurring massive API costs.

48. **Q: What is the difference between synchronous and asynchronous architectures?**
    **A:** In a synchronous architecture (like traditional Django/Flask), a request blocks the thread until the database or LLM network call completes. In our asynchronous FastAPI architecture, the thread yields control during I/O wait times, allowing a single worker to handle thousands of concurrent requests while waiting for external services.

49. **Q: How does the system handle "Out-of-Domain" questions (e.g., "What is the weather?")**
    **A:** The intent classifier and the system prompt are designed to reject non-school-related queries. If the LLM generates a SQL query that doesn't reference our whitelisted schema, or if the initial NLP classifier scores the query as completely unrelated, it returns a canned response ("I can only assist with school operations").

50. **Q: What is the purpose of `pydantic.SecretStr` in our config file?**
    **A:** `SecretStr` prevents sensitive data (like the OpenAI API Key or Database Password) from being accidentally logged, printed to the console, or exposed in error traces. When printed, it displays as `**********`. The value must be explicitly accessed using `.get_secret_value()`.

51. **Q: Explain how we handled connection pooling timeouts.**
    **A:** If the database becomes unresponsive, queries could hang indefinitely, exhausting the connection pool and crashing the app. We configured SQLAlchemy with `pool_timeout=30` (seconds to wait for a connection) and execute LLM requests with strict read timeouts to ensure requests fail fast and release resources gracefully.

## Docker & DevOps
52. **Q: What is a multi-stage Docker build, and why did we use it?**
    **A:** A multi-stage build uses one container image to compile dependencies (e.g., `gcc`, `python-dev`) and a second, much smaller base image to run the final application. We simply copy the installed packages from the builder stage. This drastically reduces the final image size and removes attack vectors (like compilers) from the production container.

53. **Q: Why does our Dockerfile switch to a non-root user (UID 1001)?**
    **A:** Running containers as `root` is a severe security vulnerability. If an attacker gains remote code execution (RCE) inside the container, running as root might allow them to break out into the host system. Creating a dedicated `appuser` strictly limits container privileges.

54. **Q: What does the `--no-cache-dir` flag do when running `pip install` in Docker?**
    **A:** It prevents pip from saving the downloaded package `.whl` files to the local cache. In a Docker build, caching these files permanently bloats the image size with redundant data that will never be used again.

55. **Q: Explain the purpose of `docker-compose.yml` in this project.**
    **A:** `docker-compose` orchestrates multi-container applications. Our file defines the `backend` (FastAPI) and `frontend` (React) services, mounts local directories as volumes for hot-reloading during development, maps ports, and sets environment variables in a single declarative file.

56. **Q: Why do we use `uvicorn` in production if FastAPI has a built-in server?**
    **A:** FastAPI is a framework, not a production web server. `uvicorn` is a lightning-fast ASGI server that runs the FastAPI application. In true production (for multi-core scaling), `uvicorn` is often managed by `gunicorn` to spawn multiple worker processes that handle concurrent connections across CPU cores.

57. **Q: What is the `CMD` instruction in a Dockerfile?**
    **A:** `CMD` provides the default command that executes when a container is started from the image. For our backend, it's `["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]`, which tells the container to start the web server listening on all network interfaces.

58. **Q: How do environment variables (`.env`) interact with Docker Compose?**
    **A:** Docker Compose automatically reads the `.env` file in the same directory and injects those variables into the container's environment. This allows us to keep secrets (like API keys) entirely out of the codebase and `docker-compose.yml` file, adhering to Twelve-Factor App principles.

59. **Q: What is the difference between `ADD` and `COPY` in a Dockerfile?**
    **A:** `COPY` simply copies files from the host into the container. `ADD` can do the same, but it also supports downloading files from remote URLs and automatically extracting tar archives. Best practice dictates using `COPY` unless the extraction features of `ADD` are specifically needed, to ensure predictability.

60. **Q: How did we optimize the Docker cache layers in our Dockerfile?**
    **A:** We copied the `requirements.txt` file and ran `pip install` *before* copying the rest of the application source code. Docker caches layers; because application code changes frequently but dependencies change rarely, this ordering prevents Docker from reinstalling pip packages on every code edit, speeding up build times significantly.

## CI/CD Pipeline
61. **Q: What is GitHub Actions, and how is it triggered in our project?**
    **A:** GitHub Actions is a CI/CD platform integrated into GitHub. In our `.github/workflows/ci.yml`, we configured it to trigger automatically `on: [push, pull_request]` to the `main` branch. This ensures that every code change is tested and validated before it can be merged.

62. **Q: Why do we run linting (`ruff`) before running tests (`pytest`) in the CI pipeline?**
    **A:** Linting is a fast, static analysis process that catches syntax errors, formatting issues, and basic logical bugs instantly. Running it first acts as a "fail-fast" mechanism, saving CI compute minutes if the code is malformed, before running the heavier, slower test suite.

63. **Q: What does `mypy` do, and why is it part of our CI?**
    **A:** `mypy` is a static type checker for Python. It analyzes our code's type hints (`List[str]`, `Dict`, etc.) without running the code, catching type mismatch bugs (e.g., passing a string to a function expecting an integer) before they ever reach production.

64. **Q: Explain the `bandit` step in our CI pipeline.**
    **A:** `bandit` is a SAST (Static Application Security Testing) tool for Python. It scans the source code for common security vulnerabilities, such as hardcoded passwords, weak cryptography, insecure YAML parsing, and dangerous `exec()` usage.

65. **Q: What is `safety`, and how does it protect our application?**
    **A:** `safety` checks our installed dependencies (`requirements.txt`) against a known database of Common Vulnerabilities and Exposures (CVEs). If a package we rely on (like an old version of `requests`) has a known security flaw, the CI pipeline fails, forcing us to upgrade.

66. **Q: How does the CI pipeline enforce code coverage?**
    **A:** We use `pytest-cov` configured in our `pyproject.toml` with `fail_under = 80`. During the CI test execution, if the unit tests do not cover at least 80% of the codebase's lines and branches, `pytest` exits with a failure code, breaking the CI build and preventing the merge.

67. **Q: What is the purpose of the `strategy: matrix` directive in a GitHub Action?**
    **A:** A matrix strategy allows us to run the same CI workflow across multiple environments simultaneously. For example, we could define `python-version: [3.10, 3.11, 3.12]`, and GitHub will spin up three separate runners to test our code against all three versions in parallel.

68. **Q: How do we securely handle the OpenAI API Key in the CI environment?**
    **A:** In the repository's Settings > Secrets, we store the actual API key. In the `ci.yml` file, we map it to an environment variable using `${{ secrets.OPENAI_API_KEY }}`. GitHub Actions injects it at runtime and automatically masks it in the execution logs to prevent leaks.

69. **Q: What happens in the CI/CD pipeline when a Git tag (e.g., `v1.0.0`) is pushed?**
    **A:** We configured a conditional deployment step. When a tag is pushed, the CI pipeline authenticates with a container registry (like Docker Hub or GitHub Container Registry), builds the production Docker image, and pushes it with the tag version. This creates immutable artifacts ready for server deployment.

70. **Q: Why should unit tests be fully isolated from external APIs and Databases in CI?**
    **A:** If unit tests rely on a live OpenAI API or a MySQL database, they become slow, expensive, and flaky (failing due to network timeouts). We use `unittest.mock` to stub these external dependencies, ensuring our CI tests run in milliseconds, deterministically, and for free.
