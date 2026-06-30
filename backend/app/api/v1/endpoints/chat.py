import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from backend.app.api import deps
from backend.app.schemas.chat import QueryRequest, QueryResponse
from backend.app.services.chat_service import ChatService
from backend.app.core.exceptions import SQLValidationError, DatabaseExecutionError, LLMGenerationError

logger = logging.getLogger(__name__)
router = APIRouter()

# Bug Fix 1: Singleton — create one ChatService (and one LLMAgent / HTTP pool)
# per worker process, not per request. Instantiating per-request leaked connection
# pools and added ~50ms cold-start latency on every call.
_chat_service = ChatService()


@router.post("/query", response_model=QueryResponse)
def execute_natural_language_query(
    request: QueryRequest,
    db: Session = Depends(deps.get_db),
    _: str = Depends(deps.verify_api_key)
) -> QueryResponse:
    """
    Executes a natural language query against the school fee management database.
    Translates, validates, runs, and summarizes the query results.
    """
    try:
        # Bug Fix 2: Forward session_id so conversation history works.
        # Previously session_id was never passed — history was always disabled.
        result = _chat_service.process_user_query(
            query=request.query,
            db_session=db,
            session_id=request.session_id,
        )
        return QueryResponse(**result)

    except SQLValidationError as ve:
        logger.warning(f"Validation failure in query endpoint: {ve}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve)
        )
    except DatabaseExecutionError as de:
        logger.error(f"Database execution failure in query endpoint: {de}")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(de)
        )
    except LLMGenerationError as le:
        logger.error(f"LLM translation failure in query endpoint: {le}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(le)
        )
    except Exception as e:
        logger.exception(f"Unexpected system error occurred in query endpoint: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected internal error occurred: {e}"
        )
            
