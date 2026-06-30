from typing import Optional
from fastapi import Header, HTTPException, status
from backend.app.core.config import settings
from backend.app.db.session import get_db

# Re-export get_db
get_db = get_db


def verify_api_key(x_api_key: Optional[str] = Header(None, alias="X-API-Key")) -> Optional[str]:
    """
    Validates the incoming X-API-Key header against the FASTAPI_API_KEY environment configuration.
    If no key is configured in settings, validation is bypassed.
    """
    if settings.FASTAPI_API_KEY:
        # Bug Fix 5: settings.FASTAPI_API_KEY is SecretStr. Comparing raw str to
        # SecretStr is always False, so every valid key was rejected with 401.
        if not x_api_key or x_api_key != settings.FASTAPI_API_KEY.get_secret_value():
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing X-API-Key security header."
            )
    return x_api_key
