from __future__ import annotations

from datetime import datetime, timedelta, timezone
from sqlalchemy import case, or_, select, update
from sqlalchemy.orm import Session

from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.modules.ai_conversations.models import AIMessage, MessageSenderType, ProcessingStatus


class OutboxRepository:
    """Persistence and atomic claiming for transactional outbox events."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_id(self, event_id: str) -> OutboxEvent | None:
        return self.db.get(OutboxEvent, event_id)

    def list_by_aggregate(self, aggregate_type: str, aggregate_id: str) -> list[OutboxEvent]:
        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.aggregate_type == aggregate_type,
                OutboxEvent.aggregate_id == aggregate_id,
            )
            .order_by(OutboxEvent.created_at.asc())
        )
        return list(self.db.scalars(stmt).all())

    def claim_pending_batch(self, lock_owner: str, batch_size: int = 10) -> list[OutboxEvent]:
        """Claim up to batch_size eligible PENDING events safely across workers."""
        now = datetime.now(timezone.utc)
        dialect_name = self.db.bind.dialect.name if self.db.bind is not None else ""

        stmt = (
            select(OutboxEvent)
            .where(
                OutboxEvent.status == OutboxStatus.PENDING,
                OutboxEvent.available_at <= now,
            )
            .order_by(OutboxEvent.available_at.asc(), OutboxEvent.created_at.asc())
            .limit(batch_size)
        )
        if dialect_name == "postgresql":
            stmt = stmt.with_for_update(skip_locked=True)

        candidates = list(self.db.scalars(stmt).all())
        if not candidates:
            return []

        claimed: list[OutboxEvent] = []
        for event in candidates:
            upd = (
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event.id,
                    OutboxEvent.status == OutboxStatus.PENDING,
                )
                .values(
                    status=OutboxStatus.PROCESSING,
                    locked_at=now,
                    lock_owner=lock_owner,
                    updated_at=now,
                )
            )
            res = self.db.execute(upd)
            if (res.rowcount or 0) == 1:
                claimed.append(event)

        self.db.commit()
        for event in claimed:
            self.db.refresh(event)
        return claimed

    def mark_processed(self, event_id: str, attempts: int) -> None:
        now = datetime.now(timezone.utc)
        stmt = (
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .values(
                status=OutboxStatus.PROCESSED,
                attempts=attempts,
                processed_at=now,
                last_error=None,
                locked_at=None,
                lock_owner=None,
                updated_at=now,
            )
        )
        self.db.execute(stmt)
        self.db.commit()

    def mark_processed_with_ai_message(
        self,
        event_id: str,
        aggregate_type: str,
        aggregate_id: str,
        attempts: int,
        ack_lease_seconds: int,
    ) -> bool:
        """Atomically mark OutboxEvent PROCESSED and transition unclaimed AIMessage to PROCESSING."""
        now = datetime.now(timezone.utc)
        try:
            if aggregate_type == "AI_MESSAGE" and aggregate_id:
                self.db.execute(
                    update(AIMessage)
                    .where(
                        AIMessage.id == aggregate_id,
                        AIMessage.sender_type == MessageSenderType.USER,
                        AIMessage.processing_status == ProcessingStatus.PENDING,
                        AIMessage.lease_token.is_(None),
                        or_(
                            AIMessage.current_outbox_event_id == event_id,
                            AIMessage.current_outbox_event_id.is_(None),
                        ),
                    )
                    .values(
                        processing_status=ProcessingStatus.PROCESSING,
                        lease_expires_at=case(
                            (
                                AIMessage.requires_claim_lease.is_(True),
                                now + timedelta(seconds=ack_lease_seconds),
                            ),
                            else_=None,
                        ),
                        updated_at=now,
                    )
                )

            res = self.db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event_id,
                    OutboxEvent.status == OutboxStatus.PROCESSING,
                )
                .values(
                    status=OutboxStatus.PROCESSED,
                    attempts=attempts,
                    processed_at=now,
                    last_error=None,
                    locked_at=None,
                    lock_owner=None,
                    updated_at=now,
                )
            )
            if (res.rowcount or 0) != 1:
                self.db.rollback()
                return False

            self.db.commit()
            return True
        except Exception:
            self.db.rollback()
            raise

    def schedule_retry(
        self,
        event_id: str,
        attempts: int,
        next_available_at: datetime,
        error_message: str,
    ) -> None:
        now = datetime.now(timezone.utc)
        stmt = (
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .values(
                status=OutboxStatus.PENDING,
                attempts=attempts,
                available_at=next_available_at,
                last_error=error_message[:500],
                locked_at=None,
                lock_owner=None,
                updated_at=now,
            )
        )
        self.db.execute(stmt)
        self.db.commit()

    def mark_failed(self, event_id: str, attempts: int, error_message: str) -> None:
        now = datetime.now(timezone.utc)
        stmt = (
            update(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .values(
                status=OutboxStatus.FAILED,
                attempts=attempts,
                last_error=error_message[:500],
                locked_at=None,
                lock_owner=None,
                updated_at=now,
            )
        )
        self.db.execute(stmt)
        self.db.commit()

    def mark_failed_with_ai_message(
        self,
        event_id: str,
        aggregate_type: str,
        aggregate_id: str,
        attempts: int,
        error_message: str,
    ) -> bool:
        """Atomically mark OutboxEvent FAILED and fail its associated unclaimed AIMessage."""
        now = datetime.now(timezone.utc)
        sanitized = error_message[:500]
        try:
            if aggregate_type == "AI_MESSAGE" and aggregate_id:
                self.db.execute(
                    update(AIMessage)
                    .where(
                        AIMessage.id == aggregate_id,
                        AIMessage.sender_type == MessageSenderType.USER,
                        AIMessage.current_outbox_event_id == event_id,
                        AIMessage.lease_token.is_(None),
                        AIMessage.processing_status.in_(
                            [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]
                        ),
                    )
                    .values(
                        processing_status=ProcessingStatus.FAILED,
                        error_message=sanitized,
                        lease_expires_at=None,
                        updated_at=now,
                    )
                )

            res = self.db.execute(
                update(OutboxEvent)
                .where(
                    OutboxEvent.id == event_id,
                    OutboxEvent.status == OutboxStatus.PROCESSING,
                )
                .values(
                    status=OutboxStatus.FAILED,
                    attempts=attempts,
                    last_error=sanitized,
                    locked_at=None,
                    lock_owner=None,
                    updated_at=now,
                )
            )
            if (res.rowcount or 0) != 1:
                self.db.rollback()
                return False
            self.db.commit()
            return True
        except Exception:
            self.db.rollback()
            raise

    def reclaim_stale_locks(self, stale_after_seconds: int = 60) -> int:
        """Reset PROCESSING events whose lock expired (e.g. after a process crash)."""
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=stale_after_seconds)
        stmt = (
            update(OutboxEvent)
            .where(
                OutboxEvent.status == OutboxStatus.PROCESSING,
                OutboxEvent.locked_at < cutoff,
            )
            .values(
                status=OutboxStatus.PENDING,
                locked_at=None,
                lock_owner=None,
                updated_at=now,
            )
        )
        res = self.db.execute(stmt)
        self.db.commit()
        return int(res.rowcount or 0)
