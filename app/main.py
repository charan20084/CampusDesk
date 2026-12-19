from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.exceptions import register_exception_handlers
from app.core.outbox.dispatcher import OutboxDispatcher
from app.core.outbox.repository import OutboxRepository
from app.modules.ai_conversations.repository import ConversationRepository

# Import all ORM models so SQLAlchemy Base.metadata is fully populated
from app.core.outbox import models as _outbox_models  # noqa: F401
from app.modules.ai_conversations import models as _ai_models  # noqa: F401
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.departments import models as _dept_models  # noqa: F401
from app.modules.knowledge import models as _knowledge_models  # noqa: F401
from app.modules.notifications import models as _notif_models  # noqa: F401
from app.modules.tickets import models as _ticket_models  # noqa: F401

from app.api.router import api_router

logger = logging.getLogger(__name__)


def _run_outbox_tick() -> None:
    settings = get_settings()
    with SessionLocal() as db:
        try:
            ConversationRepository(db).recover_stale_processing_messages(
                max_recovery_attempts=settings.ai_message_max_recovery_attempts,
                batch_size=settings.outbox_batch_size,
            )
        except Exception as exc:
            db.rollback()
            logger.warning("Stale message recovery error: %s", type(exc).__name__)
        OutboxDispatcher(db).run_once()


async def _outbox_worker_loop(stop_event: asyncio.Event, poll_interval: float) -> None:
    while not stop_event.is_set():
        try:
            await asyncio.to_thread(_run_outbox_tick)
        except Exception as exc:
            logger.warning("Outbox dispatcher tick error: %s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
        except asyncio.TimeoutError:
            continue


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    stop_event = asyncio.Event()
    worker_task: asyncio.Task[None] | None = None

    if settings.outbox_dispatcher_enabled:
        try:
            with SessionLocal() as db:
                reclaimed = OutboxRepository(db).reclaim_stale_locks(settings.outbox_lock_timeout_seconds)
                if reclaimed:
                    logger.info("outbox.reclaimed_stale_locks count=%s", reclaimed)
        except Exception as exc:
            logger.warning("Outbox startup lock-reclaim skipped: %s", type(exc).__name__)

        worker_task = asyncio.create_task(
            _outbox_worker_loop(stop_event, settings.outbox_poll_interval_seconds)
        )

    try:
        yield
    finally:
        if worker_task is not None:
            stop_event.set()
            worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker_task


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_production_secrets()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="CampusDesk modular monolithic backend for Yugmora 2026",
        lifespan=lifespan,
    )

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.api_v1_prefix)

    @app.get("/health", tags=["Health"])
    def health_check() -> dict[str, str]:
        return {"status": "ok", "service": settings.app_name}

    return app


app = create_app()
