from __future__ import annotations

from fastapi import FastAPI

from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers

# Import all ORM models so SQLAlchemy Base.metadata is fully populated
from app.modules.ai_conversations import models as _ai_models  # noqa: F401
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.departments import models as _dept_models  # noqa: F401
from app.modules.knowledge import models as _knowledge_models  # noqa: F401
from app.modules.notifications import models as _notif_models  # noqa: F401
from app.modules.tickets import models as _ticket_models  # noqa: F401

from app.api.router import api_router


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_production_secrets()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="CampusDesk modular monolithic backend for Yugmora 2026",
    )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_v1_prefix)

    @app.get("/health", tags=["Health"])
    def health_check() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name}

    return app


app = create_app()
