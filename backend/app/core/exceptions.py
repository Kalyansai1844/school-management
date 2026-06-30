class AIAssistantException(Exception):
    """Base exception class for all application errors."""
    pass


class SQLValidationError(AIAssistantException):
    """Raised when generated SQL fails safety or syntax validation."""
    pass


class LLMGenerationError(AIAssistantException):
    """Raised when LLM translation or connection fails."""
    pass


class DatabaseExecutionError(AIAssistantException):
    """Raised when database query execution fails."""
    pass
