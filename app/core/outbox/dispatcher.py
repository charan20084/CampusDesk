from __future__ import annotations

import logging
import socket
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.n8n_client import N8nWebhookDispatcher, WorkflowDispatcher
from app.core.outbox.repository import OutboxRepository
from app.modules.ai_conversations.repository import ConversationRepository

logger = logging.getLogger(__name__)

_EVENT_WEBHOOK_PATHS: dict[str, str] = {
    "ai.message.queued": "ai-message",
}


def compute_backoff_seconds(
    attempt: int,
    base_seconds: float = 5.0,
    max_seconds: float = 300.0,
) -> float:
    """Compute bounded exponential backoff delay in seconds for a 1-based attempt count."""
    exponent = max(attempt - 1, 0)
    return min(base_seconds * (2**exponent), max_seconds)


class OutboxDispatcher:
    """Claims pending outbox events and delivers them reliably to n8n."""

    def __init__(
        self,
        db: Session,
        dispatcher: WorkflowDispatcher | None = None,
        lock_owner: str | None = None,
        batch_size: int | None = None,
        base_backoff_seconds: float | None = None,
        max_backoff_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        self.db = db
        self.repo = OutboxRepository(db)
        self.conversations = ConversationRepository(db)
        self.dispatcher = dispatcher or N8nWebhookDispatcher()
        self.lock_owner = lock_owner or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.batch_size = batch_size if batch_size is not None else settings.outbox_batch_size
        self.base_backoff_seconds = (
            base_backoff_seconds if base_backoff_seconds is not None else settings.outbox_base_backoff_seconds
        )
        self.max_backoff_seconds = (
            max_backoff_seconds if max_backoff_seconds is not None else settings.outbox_max_backoff_seconds
        )

    def run_once(self) -> int:
        """Claim and process up to batch_size eligible events. Returns count processed/attempted."""
        claimed = self.repo.claim_pending_batch(
            lock_owner=self.lock_owner,
            batch_size=self.batch_size,
        )
        if not claimed:
            return 0

        for event in claimed:
            logger.info(
                "outbox.event_claimed event_id=%s event_type=%s aggregate_id=%s lock_owner=%s",
                event.id,
                event.event_type,
                event.aggregate_id,
                self.lock_owner,
            )
            next_attempt = event.attempts + 1
            logger.info(
                "outbox.dispatch_attempt event_id=%s attempt=%s max_attempts=%s",
                event.id,
                next_attempt,
                event.max_attempts,
            )

            webhook_path = _EVENT_WEBHOOK_PATHS.get(event.event_type)
            if not webhook_path:
                self.repo.mark_failed_with_ai_message(
                    event.id,
                    aggregate_type=event.aggregate_type,
                    aggregate_id=event.aggregate_id,
                    attempts=next_attempt,
                    error_message=f"Unsupported outbox event_type '{event.event_type}'",
                )
                logger.error("outbox.dispatch_failed_permanent event_id=%s reason=unsupported_event_type", event.id)
                continue

            result = self.dispatcher.dispatch_with_result(webhook_path, event.payload)
            if result.ok:
                settings = get_settings()
                self.repo.mark_processed_with_ai_message(
                    event.id,
                    aggregate_type=event.aggregate_type,
                    aggregate_id=event.aggregate_id,
                    attempts=next_attempt,
                    ack_lease_seconds=settings.ai_message_ack_lease_seconds,
                )
                logger.info(
                    "outbox.dispatch_succeeded event_id=%s aggregate_id=%s attempts=%s",
                    event.id,
                    event.aggregate_id,
                    next_attempt,
                )
            else:
                sanitized_err = result.error_message or "Unknown dispatch failure"
                if result.is_permanent or next_attempt >= event.max_attempts:
                    self.repo.mark_failed_with_ai_message(
                        event.id,
                        aggregate_type=event.aggregate_type,
                        aggregate_id=event.aggregate_id,
                        attempts=next_attempt,
                        error_message=sanitized_err,
                    )
                    logger.error(
                        "outbox.dispatch_failed_permanent event_id=%s attempts=%s permanent=%s error=%s",
                        event.id,
                        next_attempt,
                        result.is_permanent,
                        sanitized_err,
                    )
                else:
                    delay = compute_backoff_seconds(
                        next_attempt,
                        base_seconds=self.base_backoff_seconds,
                        max_seconds=self.max_backoff_seconds,
                    )
                    next_available = datetime.now(timezone.utc) + timedelta(seconds=delay)
                    self.repo.schedule_retry(
                        event.id,
                        attempts=next_attempt,
                        next_available_at=next_available,
                        error_message=sanitized_err,
                    )
                    logger.warning(
                        "outbox.retry_scheduled event_id=%s attempts=%s delay_seconds=%.1f error=%s",
                        event.id,
                        next_attempt,
                        delay,
                        sanitized_err,
                    )

        return len(claimed)
