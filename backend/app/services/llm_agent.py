import logging
import re
import time
from typing import Any, Dict, List

from openai import AzureOpenAI, OpenAI, APIStatusError, APIConnectionError, RateLimitError

from backend.app.core.config import settings
from backend.app.core.exceptions import LLMGenerationError

logger = logging.getLogger(__name__)


def clean_sql_output(sql: str) -> str:
    """
    Removes markdown code block formatting (e.g., ```sql ... ```)
    that LLMs sometimes wrap around SQL outputs.
    """
    sql = sql.strip()
    if sql.startswith("```"):
        sql = re.sub(r"^```(?:sql)?\s*", "", sql, flags=re.IGNORECASE)
        sql = re.sub(r"\s*```$", "", sql)
    # Remove leading/trailing semi-colons or newlines
    return sql.strip().rstrip(";")


class LLMAgent:
    """
    Production-grade LLM Gateway Engine for AI-to-SQL tasks.
    Supports both standard OpenAI and Azure OpenAI.
    Configures retries, timeouts, handles transient failures, and tracks telemetry.
    """

    def __init__(self) -> None:
        self.api_type = settings.OPENAI_API_TYPE
        self.temperature = settings.LLM_TEMPERATURE
        self.timeout = settings.LLM_TIMEOUT
        self.max_retries = settings.LLM_MAX_RETRIES

        if self.api_type == "azure":
            if not settings.AZURE_OPENAI_ENDPOINT or not settings.AZURE_OPENAI_API_KEY:
                raise ValueError(
                    "AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY must be set in the environment when OPENAI_API_TYPE is 'azure'."
                )
            self.client = AzureOpenAI(
                api_key=settings.AZURE_OPENAI_API_KEY.get_secret_value(),
                api_version=settings.AZURE_OPENAI_API_VERSION,
                azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
                timeout=self.timeout,
                max_retries=self.max_retries,
            )
            # Deployment name represents the model deployment key in Azure
            self.model = settings.AZURE_OPENAI_DEPLOYMENT_NAME or settings.LLM_MODEL
        else:
            self.client = OpenAI(
                api_key=settings.OPENAI_API_KEY.get_secret_value(),
                timeout=self.timeout,
                max_retries=self.max_retries,
            )
            self.model = settings.LLM_MODEL

    def _execute_completion(
        self, messages: List[Dict[str, Any]], temperature: float | None = None
    ) -> str:
        """
        Executes a chat completion call with telemetry tracking and error routing.
        """
        temp = temperature if temperature is not None else self.temperature
        start_time = time.perf_counter()
        
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                messages=messages,  # type: ignore
                temperature=temp,
            )
            duration_ms = (time.perf_counter() - start_time) * 1000
            
            # Telemetry extraction
            usage = getattr(response, "usage", None)
            prompt_tokens = usage.prompt_tokens if usage else 0
            completion_tokens = usage.completion_tokens if usage else 0
            total_tokens = usage.total_tokens if usage else 0
            
            logger.info(
                "LLM call completed. Model: %s | Provider: %s | Duration: %.2fms | "
                "Tokens: [Prompt: %d, Completion: %d, Total: %d]",
                self.model,
                self.api_type,
                duration_ms,
                prompt_tokens,
                completion_tokens,
                total_tokens,
            )
            
            content = response.choices[0].message.content
            if content is None:
                raise LLMGenerationError("LLM returned an empty response.")
            return content

        except (RateLimitError, APIConnectionError, APIStatusError) as api_err:
            logger.error(
                "LLM API error encountered. Provider: %s | Model: %s | Error: %s",
                self.api_type,
                self.model,
                api_err,
            )
            raise LLMGenerationError(f"LLM communication failed: {api_err}") from api_err
        except Exception as err:
            logger.exception("Unexpected error during LLM execution: %s", err)
            raise LLMGenerationError(f"Unexpected LLM generation error: {err}") from err

    def generate_sql(self, messages: List[Dict[str, Any]]) -> str:
        """
        Translates a natural language question context into clean SELECT SQL.
        """
        logger.info("Executing LLM SQL generation...")
        raw_sql = self._execute_completion(messages)
        clean_sql = clean_sql_output(raw_sql)
        logger.debug("Cleaned Generated SQL: %s", clean_sql)
        return clean_sql

    def correct_sql(self, messages: List[Dict[str, Any]]) -> str:
        """
        Corrects a previously failed SQL statement using execution context feedback.
        """
        logger.info("Executing LLM SQL self-correction...")
        raw_sql = self._execute_completion(messages)
        clean_sql = clean_sql_output(raw_sql)
        logger.debug("Cleaned Corrected SQL: %s", clean_sql)
        return clean_sql

    def summarize(self, messages: List[Dict[str, Any]]) -> str:
        """
        Summarizes database execution results into conversational plain English.
        """
        logger.info("Executing LLM result summarization...")
        # Summaries use a slightly higher temperature (e.g. 0.3) for natural wording
        summary = self._execute_completion(messages, temperature=0.3)
        return summary.strip()
