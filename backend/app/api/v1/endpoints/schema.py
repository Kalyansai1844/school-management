from fastapi import APIRouter, Depends
from backend.app.api import deps
from backend.app.services.schema_loader import get_minified_schema

router = APIRouter()


@router.get("/metadata")
def retrieve_minified_database_schema(
    _: str = Depends(deps.verify_api_key)
) -> dict:
    """
    Returns the active minified database schema representation used by the LLM.
    """
    return {"schema": get_minified_schema()}
