from typing import List, Any, Optional
from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    query: str = Field(
        ...,
        min_length=3,
        max_length=500,
        examples=["How many vacancies are left in Class 1?"]
    )
    # Bug Fix 3: session_id was referenced in chat.py but not declared in
    # QueryRequest. Without this field the API could not accept it, so
    # conversation history was permanently broken end-to-end.
    session_id: Optional[str] = Field(
        default=None,
        description="Optional session identifier for multi-turn conversation memory."
    )


class QueryResponse(BaseModel):
    query: str
    generated_sql: str
    columns: List[str]
    rows: List[List[Any]]
    summary: str
    domain: str          # Bug Fix 6: chat_service always returns 'domain'; missing
    execution_time_ms: float  # field caused QueryResponse(**result) to raise
