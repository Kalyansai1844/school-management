from fastapi import APIRouter
from backend.app.api.v1.endpoints import chat, schema

api_router = APIRouter()

# Register routes under v1 namespaces
api_router.include_router(chat.router, prefix="/chat", tags=["chat"])
api_router.include_router(schema.router, prefix="/schema", tags=["schema"])
