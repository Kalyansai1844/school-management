import os
import logging
from typing import Dict, Any, Optional
import requests

logger = logging.getLogger(__name__)

# Load backend parameters from system environment
BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000").rstrip("/")
API_KEY = os.getenv("FASTAPI_API_KEY", "test_api_key")


class SchoolAPIClient:
    @staticmethod
    def _get_headers() -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json"
        }
        if API_KEY:
            headers["X-API-Key"] = API_KEY
        return headers

    @classmethod
    def query_assistant(cls, prompt: str) -> Dict[str, Any]:
        """
        Sends the natural language query to the FastAPI backend helper.
        """
        url = f"{BACKEND_URL}/api/v1/chat/query"
        payload = {"query": prompt}
        
        try:
            response = requests.post(
                url, 
                json=payload, 
                headers=cls._get_headers(),
                timeout=30.0  # Allow buffer time for LLM response
            )
            
            if response.status_code == 200:
                return response.json()
                
            # Error mapping
            try:
                error_detail = response.json().get("detail", response.text)
            except Exception:
                error_detail = response.text
                
            return {
                "error": True,
                "status_code": response.status_code,
                "message": f"Server Error ({response.status_code}): {error_detail}"
            }
            
        except requests.exceptions.RequestException as re:
            logger.error(f"Network error querying assistant: {re}")
            return {
                "error": True,
                "message": f"Connection to backend failed. Make sure the FastAPI service is running at {BACKEND_URL}."
            }

    @classmethod
    def get_database_schema(cls) -> Optional[str]:
        """
        Requests minified database schema representation from metadata endpoints.
        """
        url = f"{BACKEND_URL}/api/v1/schema/metadata"
        try:
            response = requests.get(url, headers=cls._get_headers(), timeout=10.0)
            if response.status_code == 200:
                return response.json().get("schema")
            return None
        except Exception as e:
            logger.error(f"Failed to fetch database schema: {e}")
            return None
