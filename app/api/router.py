from __future__ import annotations

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.agents.router import router as internal_agents_router
from app.core.database import get_db
from app.modules.ai_conversations.router import router as ai_conversations_router
from app.modules.auth.router import router as auth_router
from app.modules.departments.router import router as departments_router
from app.modules.knowledge.router import router as knowledge_router
from app.modules.notifications.router import router as notifications_router
from app.modules.reporting.router import router as reporting_router
from app.modules.tickets.router import router as tickets_router

api_router = APIRouter()


@api_router.get("/health/database", tags=["Health"])
def database_health_check(db: Session = Depends(get_db)) -> JSONResponse:
    """Verify live database connectivity without exposing credentials or internal errors."""
    try:
        db.execute(text("SELECT 1"))
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={"status": "ok", "database": "connected"},
        )
    except Exception:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "database": "unavailable"},
        )


api_router.include_router(auth_router)
api_router.include_router(departments_router)
api_router.include_router(knowledge_router)
api_router.include_router(ai_conversations_router)
api_router.include_router(tickets_router)
api_router.include_router(notifications_router)
api_router.include_router(reporting_router)
api_router.include_router(internal_agents_router)
