import pytest
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.core.config import settings
from pydantic import SecretStr

client = TestClient(app)


from unittest.mock import patch

@patch("backend.app.main.get_engine")
def test_health_endpoint(mock_get_engine):
    """Verify that the health check endpoint is reachable."""
    mock_conn = mock_get_engine.return_value.connect.return_value
    mock_conn.close.return_value = None
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert "database" in data


def test_unauthorized_schema_access():
    """Verify that accessing api endpoints without X-API-Key is blocked when configured."""
    # Temporarily set API key settings context
    original_key = settings.FASTAPI_API_KEY
    settings.FASTAPI_API_KEY = SecretStr("secure_test_key")
    
    try:
        response = client.get("/api/v1/schema/metadata")
        assert response.status_code == 401
    finally:
        settings.FASTAPI_API_KEY = original_key


def test_authorized_schema_access():
    """Verify that accessing endpoints with correct X-API-Key is allowed."""
    original_key = settings.FASTAPI_API_KEY
    settings.FASTAPI_API_KEY = SecretStr("secure_test_key")
    
    try:
        response = client.get(
            "/api/v1/schema/metadata",
            headers={"X-API-Key": "secure_test_key"}
        )
        assert response.status_code == 200
        data = response.json()
        assert "schema" in data
    finally:
        settings.FASTAPI_API_KEY = original_key
