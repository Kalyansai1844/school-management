import sys
import logging
from typing import Literal, Optional
from urllib.parse import quote_plus

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """
    Application configuration loaded from environment variables and .env file.
    All secrets use SecretStr to prevent accidental exposure in logs or tracebacks.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # "ignore" is intentional: OS-level env vars and unrelated .env
        # keys should not raise errors, but a startup log confirms what was loaded.
        extra="ignore",
    )

    # ── Core System ──────────────────────────────────────────────────────────
    PROJECT_NAME: str = "AI School Assistant"
    ENVIRONMENT: str = "development"

    # Constrained to Python's legal logging level names — invalid values fail at startup.
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # ── Security ─────────────────────────────────────────────────────────────
    # SecretStr prevents values from appearing in stack traces, repr(), and model_dump().
    FASTAPI_API_KEY: Optional[SecretStr] = None
    OPENAI_API_KEY: SecretStr

    # ── Database ─────────────────────────────────────────────────────────────
    MYSQL_HOST: str = "localhost"
    MYSQL_PORT: int = 3306
    MYSQL_USER: str
    MYSQL_PASSWORD: SecretStr
    MYSQL_DATABASE: str

    # Optional override: if provided, used as-is; otherwise assembled from components.
    DATABASE_URL: Optional[str] = None

    # ── Connection Pool ───────────────────────────────────────────────────────
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE: int = 3600         # seconds — prevents MySQL 8-hour idle drop
    DB_POOL_TIMEOUT: int = 10           # seconds — max wait for a pool slot; fail fast under load
    DB_QUERY_TIMEOUT: float = 5.0       # seconds — max query execution time limit

    # ── LLM ──────────────────────────────────────────────────────────────────
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_TEMPERATURE: float = 0.0
    LLM_TIMEOUT: float = 15.0
    LLM_MAX_RETRIES: int = 3
    OPENAI_API_TYPE: Literal["openai", "azure"] = "openai"
    AZURE_OPENAI_API_KEY: Optional[SecretStr] = None
    AZURE_OPENAI_ENDPOINT: Optional[str] = None
    AZURE_OPENAI_API_VERSION: str = "2024-02-15-preview"
    AZURE_OPENAI_DEPLOYMENT_NAME: Optional[str] = None

    # ── Validators ───────────────────────────────────────────────────────────

    @field_validator("LLM_TEMPERATURE", mode="before")
    @classmethod
    def validate_temperature(cls, v: float) -> float:
        """OpenAI accepts 0.0–2.0 only. Reject out-of-range values at startup."""
        v = float(v)
        if not 0.0 <= v <= 2.0:
            raise ValueError(
                f"LLM_TEMPERATURE must be between 0.0 and 2.0, got {v}"
            )
        return v

    @model_validator(mode="after")
    def assemble_database_url(self) -> "Settings":
        """
        Assembles DATABASE_URL from individual MySQL components if not explicitly set.

        Runs AFTER all fields are resolved (model_validator mode='after'), avoiding
        the fragile field-ordering dependency of field_validator + info.data.

        Uses urllib.parse.quote_plus to safely encode passwords containing
        special characters such as @, /, :, or # which would otherwise break
        the connection URL.
        """
        if not self.DATABASE_URL:
            password_raw = self.MYSQL_PASSWORD.get_secret_value()
            # URL-encode the password so special chars don't corrupt the DSN
            password_encoded = quote_plus(password_raw)
            self.DATABASE_URL = (
                f"mysql+pymysql://{self.MYSQL_USER}:{password_encoded}"
                f"@{self.MYSQL_HOST}:{self.MYSQL_PORT}/{self.MYSQL_DATABASE}"
            )
        return self

    # ── Convenience Helpers ───────────────────────────────────────────────────

    @property
    def is_production(self) -> bool:
        """True when running in a production environment.
        Use to enable/disable debug features or tighten security controls."""
        return self.ENVIRONMENT.lower() == "production"

    def openai_api_key(self) -> str:
        """Returns the raw OpenAI API key string for SDK consumption."""
        return self.OPENAI_API_KEY.get_secret_value()

    def fastapi_api_key(self) -> Optional[str]:
        """Returns the raw FastAPI API key string, or None if not configured."""
        return self.FASTAPI_API_KEY.get_secret_value() if self.FASTAPI_API_KEY else None


# ── Singleton Instantiation ───────────────────────────────────────────────────
# Wrapped in a try/except to emit a clean, readable error instead of a raw
# Pydantic ValidationError traceback when required env vars are missing.
try:
    settings = Settings()
    logger.info(
        "Configuration loaded successfully. "
        "Environment=%s | DB=%s@%s:%s/%s | LLM=%s",
        settings.ENVIRONMENT,
        settings.MYSQL_USER,
        settings.MYSQL_HOST,
        settings.MYSQL_PORT,
        settings.MYSQL_DATABASE,
        settings.LLM_MODEL,
    )
except Exception as exc:  # noqa: BLE001
    # Print a human-readable message before exiting — raw Pydantic errors are hard to parse
    print(
        "\n[FATAL] Configuration Error — the application cannot start.\n"
        "Check that all required environment variables are set in your .env file.\n"
        f"Details: {exc}\n",
        file=sys.stderr,
    )
    sys.exit(1)
