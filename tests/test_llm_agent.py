import pytest
from unittest.mock import MagicMock, patch
from backend.app.core.exceptions import LLMGenerationError
from backend.app.services.llm_agent import LLMAgent, clean_sql_output
from backend.app.core.config import settings


def test_clean_sql_output():
    """Verify that clean_sql_output strips markdown and trailing semicolons."""
    assert clean_sql_output("```sql\nSELECT * FROM test;\n```") == "SELECT * FROM test"
    assert clean_sql_output("```\nSELECT * FROM test;\n```") == "SELECT * FROM test"
    assert clean_sql_output("SELECT * FROM test;") == "SELECT * FROM test"
    assert clean_sql_output("   SELECT * FROM test;   ") == "SELECT * FROM test"


@patch("backend.app.services.llm_agent.OpenAI")
def test_llm_agent_init_openai(mock_openai):
    """Verify standard OpenAI client initialization."""
    # Temporarily set to openai type
    original_type = settings.OPENAI_API_TYPE
    settings.OPENAI_API_TYPE = "openai"

    try:
        agent = LLMAgent()
        assert agent.api_type == "openai"
        assert agent.model == "gpt-4o-mini"
        mock_openai.assert_called_once()
    finally:
        settings.OPENAI_API_TYPE = original_type


@patch("backend.app.services.llm_agent.AzureOpenAI")
def test_llm_agent_init_azure(mock_azure):
    """Verify Azure OpenAI client initialization."""
    original_type = settings.OPENAI_API_TYPE
    original_endpoint = settings.AZURE_OPENAI_ENDPOINT
    original_key = settings.AZURE_OPENAI_API_KEY

    settings.OPENAI_API_TYPE = "azure"
    settings.AZURE_OPENAI_ENDPOINT = "https://test-endpoint.openai.azure.com/"
    # Settings needs SecretStr, but in config.py it's defined as SecretStr. Let's mock a SecretStr or mock its setting.
    # Since Settings variables are loaded, let's just patch settings or construct a mock.
    from pydantic import SecretStr
    settings.AZURE_OPENAI_API_KEY = SecretStr("test-key")

    try:
        agent = LLMAgent()
        assert agent.api_type == "azure"
        mock_azure.assert_called_once()
    finally:
        settings.OPENAI_API_TYPE = original_type
        settings.AZURE_OPENAI_ENDPOINT = original_endpoint
        settings.AZURE_OPENAI_API_KEY = original_key


@patch("backend.app.services.llm_agent.OpenAI")
def test_execute_completion_success(mock_openai):
    """Verify successful completions call with telemetry."""
    original_type = settings.OPENAI_API_TYPE
    settings.OPENAI_API_TYPE = "openai"

    try:
        # Mock completion response
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        
        mock_choice = MagicMock()
        mock_choice.message.content = "SELECT * FROM test"
        
        mock_usage = MagicMock()
        mock_usage.prompt_tokens = 10
        mock_usage.completion_tokens = 20
        mock_usage.total_tokens = 30
        
        mock_response = MagicMock()
        mock_response.choices = [mock_choice]
        mock_response.usage = mock_usage
        
        mock_client.chat.completions.create.return_value = mock_response

        agent = LLMAgent()
        messages = [{"role": "user", "content": "test query"}]
        
        result = agent.generate_sql(messages)
        assert result == "SELECT * FROM test"
        mock_client.chat.completions.create.assert_called_once_with(
            model=settings.LLM_MODEL,
            messages=messages,
            temperature=0.0
        )
    finally:
        settings.OPENAI_API_TYPE = original_type


@patch("backend.app.services.llm_agent.OpenAI")
def test_execute_completion_api_error(mock_openai):
    """Verify API errors raise LLMGenerationError."""
    original_type = settings.OPENAI_API_TYPE
    settings.OPENAI_API_TYPE = "openai"

    try:
        mock_client = MagicMock()
        mock_openai.return_value = mock_client
        
        from openai import RateLimitError
        # Create a mock RateLimitError
        mock_request = MagicMock()
        mock_request.url = "https://api.openai.com/v1/chat/completions"
        mock_response = MagicMock()
        mock_response.status_code = 429
        mock_response.headers = {}
        error = RateLimitError("Rate limit exceeded", response=mock_response, body=None)
        
        mock_client.chat.completions.create.side_effect = error

        agent = LLMAgent()
        messages = [{"role": "user", "content": "test query"}]
        
        with pytest.raises(LLMGenerationError) as exc_info:
            agent.generate_sql(messages)
        
        assert "LLM communication failed" in str(exc_info.value)
    finally:
        settings.OPENAI_API_TYPE = original_type
