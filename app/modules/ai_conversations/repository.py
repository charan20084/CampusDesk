from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import logging
import secrets
import uuid
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import AppException, NotFoundError, ValidationError
from app.core.outbox.models import OutboxEvent, OutboxStatus
from app.modules.ai_conversations.models import (
    AIConversation,
    AIMessage,
    ConversationStatus,
    MessageSenderType,
    ProcessingStatus,
    TicketDraft,
    TicketDraftStatus,
)
from app.modules.knowledge.models import DocumentChunk, KnowledgeDocument

logger = logging.getLogger(__name__)


class ConversationRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_conversation(self, conversation_id: str) -> AIConversation | None:
        return self.db.get(AIConversation, conversation_id)

    def list_user_conversations(self, user_id: str) -> list[AIConversation]:
        stmt = (
            select(AIConversation)
            .where(AIConversation.user_id == user_id)
            .order_by(AIConversation.updated_at.desc())
        )
        return list(self.db.scalars(stmt).all())

    def save_conversation(self, conv: AIConversation) -> AIConversation:
        self.db.add(conv)
        self.db.commit()
        self.db.refresh(conv)
        return conv

    def get_message(self, message_id: str) -> AIMessage | None:
        return self.db.get(AIMessage, message_id)

    def get_assistant_reply_for_parent(self, parent_message_id: str) -> AIMessage | None:
        stmt = select(AIMessage).where(
            AIMessage.parent_message_id == parent_message_id,
            AIMessage.sender_type == MessageSenderType.ASSISTANT,
        )
        return self.db.scalar(stmt)

    def list_messages(self, conversation_id: str, limit: int | None = None) -> list[AIMessage]:
        if limit is None:
            stmt = (
                select(AIMessage)
                .where(AIMessage.conversation_id == conversation_id)
                .order_by(AIMessage.created_at.asc())
            )
            return list(self.db.scalars(stmt).all())

        stmt = (
            select(AIMessage)
            .where(AIMessage.conversation_id == conversation_id)
            .order_by(AIMessage.created_at.desc())
            .limit(limit)
        )
        recent_desc = list(self.db.scalars(stmt).all())
        recent_desc.reverse()
        return recent_desc

    def get_first_user_message(self, conversation_id: str) -> AIMessage | None:
        stmt = (
            select(AIMessage)
            .where(
                AIMessage.conversation_id == conversation_id,
                AIMessage.sender_type == MessageSenderType.USER,
            )
            .order_by(AIMessage.created_at.asc())
            .limit(1)
        )
        return self.db.scalar(stmt)

    def count_clarification_attempts(self, conversation_id: str) -> int:
        """Count completed assistant clarification responses across the full conversation."""
        stmt = select(func.count(AIMessage.id)).where(
            AIMessage.conversation_id == conversation_id,
            AIMessage.sender_type == MessageSenderType.ASSISTANT,
            AIMessage.processing_status == ProcessingStatus.COMPLETED,
            AIMessage.analysis_metadata.is_not(None),
            AIMessage.analysis_metadata["needs_clarification"].as_boolean().is_(True),
        )
        return int(self.db.scalar(stmt) or 0)

    def save_message(self, msg: AIMessage) -> AIMessage:
        self.db.add(msg)
        self.db.commit()
        self.db.refresh(msg)
        return msg

    def create_message_with_outbox(
        self,
        msg: AIMessage,
        outbox_event: OutboxEvent,
        resume_from_clarification: bool = False,
    ) -> AIMessage:
        """Persist AIMessage, OutboxEvent, and optional clarification resumption atomically."""
        try:
            if resume_from_clarification:
                self.db.execute(
                    update(AIConversation)
                    .where(
                        AIConversation.id == msg.conversation_id,
                        AIConversation.status == ConversationStatus.AWAITING_CLARIFICATION,
                    )
                    .values(
                        status=ConversationStatus.ACTIVE,
                        updated_at=datetime.now(timezone.utc),
                    )
                )
            self.db.add(msg)
            self.db.flush()
            outbox_event.aggregate_id = msg.id
            payload = dict(outbox_event.payload)
            payload["message_id"] = msg.id
            payload["event_id"] = outbox_event.id
            outbox_event.payload = payload
            self.db.add(outbox_event)
            self.db.flush()
            msg.current_outbox_event_id = outbox_event.id
            self.db.commit()
            self.db.refresh(msg)
            return msg
        except Exception:
            self.db.rollback()
            raise

    def mark_message_failed_if_active(
        self,
        message_id: str,
        workflow_execution_id: str,
        error_message: str,
        *,
        require_lease: bool = False,
        event_id: str | None = None,
        lease_token: str | None = None,
    ) -> bool:
        now = datetime.now(timezone.utc)
        conditions = [AIMessage.id == message_id]
        values: dict[str, object] = {
            "processing_status": ProcessingStatus.FAILED,
            "workflow_execution_id": workflow_execution_id,
            "error_message": error_message,
            "lease_expires_at": None,
            "updated_at": now,
        }
        if require_lease:
            conditions.extend(
                [
                    AIMessage.sender_type == MessageSenderType.USER,
                    AIMessage.requires_claim_lease.is_(True),
                    AIMessage.current_outbox_event_id == event_id,
                    AIMessage.processing_status == ProcessingStatus.PROCESSING,
                    AIMessage.workflow_execution_id == workflow_execution_id,
                    AIMessage.lease_token == lease_token,
                    AIMessage.lease_expires_at.is_not(None),
                    AIMessage.lease_expires_at > now,
                ]
            )
        else:
            conditions.extend(
                [
                    AIMessage.requires_claim_lease.is_(False),
                    AIMessage.lease_token.is_(None),
                    AIMessage.processing_status.in_(
                        [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]
                    ),
                ]
            )
        res = self.db.execute(
            update(AIMessage)
            .where(*conditions)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        self.db.commit()
        return (res.rowcount or 0) == 1

    def finalize_completed_callback(
        self,
        conversation_id: str,
        user_message_id: str,
        workflow_execution_id: str,
        assistant_msg: AIMessage,
        target_conversation_status: ConversationStatus,
        draft: TicketDraft | None = None,
        *,
        require_lease: bool = False,
        event_id: str | None = None,
        lease_token: str | None = None,
    ) -> tuple[bool, AIMessage | None]:
        """Atomically claim COMPLETED transition, insert assistant reply/draft, and update conversation."""
        now = datetime.now(timezone.utc)
        try:
            conditions = [
                AIMessage.id == user_message_id,
                AIMessage.conversation_id == conversation_id,
            ]
            if require_lease:
                conditions.extend(
                    [
                        AIMessage.sender_type == MessageSenderType.USER,
                        AIMessage.requires_claim_lease.is_(True),
                        AIMessage.current_outbox_event_id == event_id,
                        AIMessage.processing_status == ProcessingStatus.PROCESSING,
                        AIMessage.workflow_execution_id == workflow_execution_id,
                        AIMessage.lease_token == lease_token,
                        AIMessage.lease_expires_at.is_not(None),
                        AIMessage.lease_expires_at > now,
                    ]
                )
            else:
                conditions.extend(
                    [
                        AIMessage.requires_claim_lease.is_(False),
                        AIMessage.lease_token.is_(None),
                        AIMessage.processing_status.in_(
                            [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]
                        ),
                    ]
                )

            msg_res = self.db.execute(
                update(AIMessage)
                .where(*conditions)
                .values(
                    processing_status=ProcessingStatus.COMPLETED,
                    workflow_execution_id=workflow_execution_id,
                    error_message=None,
                    lease_expires_at=None,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if (msg_res.rowcount or 0) != 1:
                self.db.rollback()
                return (False, None)

            conv_res = self.db.execute(
                update(AIConversation)
                .where(
                    AIConversation.id == conversation_id,
                    AIConversation.status.in_(
                        [ConversationStatus.ACTIVE, ConversationStatus.AWAITING_CLARIFICATION]
                    ),
                )
                .values(
                    status=target_conversation_status,
                    updated_at=now,
                )
            )
            if (conv_res.rowcount or 0) != 1:
                self.db.rollback()
                raise ValidationError(
                    "Cannot apply AI callback to an ESCALATED_TO_TICKET or ARCHIVED conversation"
                )

            self.db.add(assistant_msg)
            if draft is not None:
                self.db.add(draft)
            self.db.commit()
            self.db.refresh(assistant_msg)
            return (True, assistant_msg)
        except Exception:
            self.db.rollback()
            raise

    def confirm_draft_and_escalate(
        self,
        draft_id: str,
        ticket_id: str,
        conversation_id: str,
    ) -> bool:
        now = datetime.now(timezone.utc)
        try:
            res = self.db.execute(
                update(TicketDraft)
                .where(
                    TicketDraft.id == draft_id,
                    TicketDraft.status == TicketDraftStatus.PENDING_CONFIRMATION,
                )
                .values(
                    status=TicketDraftStatus.CONFIRMED,
                    confirmed_ticket_id=ticket_id,
                    updated_at=now,
                )
            )
            if (res.rowcount or 0) != 1:
                self.db.rollback()
                return False

            self.db.execute(
                update(AIConversation)
                .where(
                    AIConversation.id == conversation_id,
                    AIConversation.status.in_(
                        [ConversationStatus.ACTIVE, ConversationStatus.AWAITING_CLARIFICATION]
                    ),
                )
                .values(
                    status=ConversationStatus.ESCALATED_TO_TICKET,
                    updated_at=now,
                )
            )
            self.db.commit()
            return True
        except Exception:
            self.db.rollback()
            raise

    def mark_message_processing_if_pending(
        self,
        message_id: str,
        ack_lease_seconds: int | None = None,
        expected_outbox_event_id: str | None = None,
    ) -> bool:
        now = datetime.now(timezone.utc)
        conditions = [
            AIMessage.id == message_id,
            AIMessage.processing_status == ProcessingStatus.PENDING,
            AIMessage.lease_token.is_(None),
        ]
        if expected_outbox_event_id is not None:
            conditions.append(
                or_(
                    AIMessage.current_outbox_event_id == expected_outbox_event_id,
                    AIMessage.current_outbox_event_id.is_(None),
                )
            )
        values: dict[str, object] = {
            "processing_status": ProcessingStatus.PROCESSING,
            "updated_at": now,
        }
        if ack_lease_seconds is not None:
            values["lease_expires_at"] = case(
                (AIMessage.requires_claim_lease.is_(True), now + timedelta(seconds=ack_lease_seconds)),
                else_=None,
            )
        stmt = update(AIMessage).where(*conditions).values(**values)
        res = self.db.execute(stmt)
        self.db.commit()
        return (res.rowcount or 0) == 1

    def recover_stale_processing_messages(
        self,
        max_recovery_attempts: int = 3,
        batch_size: int = 10,
    ) -> int:
        """Recover expired lease-enabled USER messages with bounded re-queueing."""
        dialect_name = self.db.bind.dialect.name if self.db.bind is not None else ""
        recovered = 0
        for _ in range(max(batch_size, 0)):
            now = datetime.now(timezone.utc)
            stmt = (
                select(AIMessage)
                .where(
                    AIMessage.sender_type == MessageSenderType.USER,
                    AIMessage.requires_claim_lease.is_(True),
                    AIMessage.processing_status.in_(
                        [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]
                    ),
                    AIMessage.lease_expires_at.is_not(None),
                    AIMessage.lease_expires_at <= now,
                    AIMessage.current_outbox_event_id.is_not(None),
                )
                .order_by(AIMessage.lease_expires_at.asc(), AIMessage.id.asc())
                .limit(1)
            )
            if dialect_name == "postgresql":
                stmt = stmt.with_for_update(skip_locked=True)

            candidate = self.db.scalar(stmt)
            if candidate is None:
                break

            try:
                old_event_id = candidate.current_outbox_event_id
                conds = [
                    AIMessage.id == candidate.id,
                    AIMessage.processing_status == candidate.processing_status,
                    AIMessage.lease_expires_at == candidate.lease_expires_at,
                    AIMessage.current_outbox_event_id == old_event_id,
                ]
                if candidate.recovery_attempts < max_recovery_attempts:
                    prev_event = self.db.get(OutboxEvent, old_event_id) if old_event_id else None
                    if prev_event is None:
                        self.db.rollback()
                        break

                    new_event_id = str(uuid.uuid4())
                    payload = dict(prev_event.payload)
                    payload["event_id"] = new_event_id
                    payload["idempotency_key"] = new_event_id
                    payload["message_id"] = candidate.id
                    payload["conversation_id"] = candidate.conversation_id

                    new_event = OutboxEvent(
                        id=new_event_id,
                        event_type=prev_event.event_type,
                        aggregate_type=prev_event.aggregate_type,
                        aggregate_id=candidate.id,
                        payload=payload,
                        status=OutboxStatus.PENDING,
                        max_attempts=prev_event.max_attempts,
                    )
                    self.db.add(new_event)
                    self.db.flush()

                    res = self.db.execute(
                        update(AIMessage)
                        .where(*conds)
                        .values(
                            processing_status=ProcessingStatus.PENDING,
                            current_outbox_event_id=new_event_id,
                            lease_token=None,
                            lease_expires_at=None,
                            lease_renewed_count=0,
                            recovery_attempts=candidate.recovery_attempts + 1,
                            updated_at=now,
                        )
                    )
                    if (res.rowcount or 0) != 1:
                        self.db.rollback()
                        continue

                    self.db.commit()
                    logger.info(
                        "outbox.stale_message_requeued message_id=%s conversation_id=%s "
                        "old_event_id=%s new_event_id=%s recovery_attempts=%s",
                        candidate.id,
                        candidate.conversation_id,
                        old_event_id,
                        new_event_id,
                        candidate.recovery_attempts + 1,
                    )
                else:
                    res = self.db.execute(
                        update(AIMessage)
                        .where(*conds)
                        .values(
                            processing_status=ProcessingStatus.FAILED,
                            lease_token=None,
                            lease_expires_at=None,
                            error_message="AI processing exceeded maximum recovery attempts",
                            updated_at=now,
                        )
                    )
                    if (res.rowcount or 0) != 1:
                        self.db.rollback()
                        continue

                    self.db.commit()
                    logger.error(
                        "outbox.stale_message_failed_exhausted message_id=%s "
                        "conversation_id=%s recovery_attempts=%s",
                        candidate.id,
                        candidate.conversation_id,
                        candidate.recovery_attempts,
                    )
                recovered += 1
            except Exception:
                self.db.rollback()
                raise

        return recovered

    @staticmethod
    def _as_utc(dt: datetime) -> datetime:
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt

    def claim_message_for_processing(
        self,
        conversation_id: str,
        message_id: str,
        event_id: str,
        workflow_execution_id: str,
        lease_seconds: int,
    ) -> AIMessage:
        """Atomically claim a lease-enabled USER AIMessage for a specific OutboxEvent."""
        conv = self.get_conversation(conversation_id)
        if not conv:
            raise NotFoundError("Conversation not found")
        if conv.status in (ConversationStatus.ARCHIVED, ConversationStatus.ESCALATED_TO_TICKET):
            raise ValidationError(f"Cannot claim message in a {conv.status.value} conversation")

        msg = self.get_message(message_id)
        if not msg or msg.conversation_id != conversation_id:
            raise NotFoundError("AIMessage not found in this conversation")
        if msg.sender_type != MessageSenderType.USER:
            raise ValidationError("Only USER messages can be claimed for AI processing")
        if not msg.requires_claim_lease:
            raise AppException(
                "Legacy message does not use claim leases",
                status_code=422,
                code="LEGACY_MESSAGE_NO_LEASE",
            )

        event = self.db.get(OutboxEvent, event_id)
        if not event:
            raise NotFoundError("OutboxEvent not found")
        if event.aggregate_type != "AI_MESSAGE" or event.aggregate_id != message_id:
            raise ValidationError("OutboxEvent does not match the target AIMessage")
        if msg.current_outbox_event_id != event_id:
            raise AppException(
                "OutboxEvent is stale for this AIMessage",
                status_code=409,
                code="STALE_OUTBOX_EVENT",
            )
        if event.status == OutboxStatus.PENDING:
            raise AppException(
                "OutboxEvent has not been dispatched yet",
                status_code=409,
                code="EVENT_NOT_DISPATCHED",
            )
        if event.status == OutboxStatus.FAILED:
            raise AppException(
                "OutboxEvent has already failed",
                status_code=409,
                code="OUTBOX_EVENT_FAILED",
            )

        now = datetime.now(timezone.utc)
        lease_token = secrets.token_urlsafe(32)
        lease_expires_at = now + timedelta(seconds=lease_seconds)

        try:
            res = self.db.execute(
                update(AIMessage)
                .where(
                    AIMessage.id == message_id,
                    AIMessage.conversation_id == conversation_id,
                    AIMessage.sender_type == MessageSenderType.USER,
                    AIMessage.requires_claim_lease.is_(True),
                    AIMessage.current_outbox_event_id == event_id,
                    AIMessage.lease_token.is_(None),
                    or_(
                        AIMessage.processing_status == ProcessingStatus.PENDING,
                        and_(
                            AIMessage.processing_status == ProcessingStatus.PROCESSING,
                            or_(
                                AIMessage.lease_expires_at.is_(None),
                                AIMessage.lease_expires_at > now,
                            ),
                        ),
                    ),
                )
                .values(
                    processing_status=ProcessingStatus.PROCESSING,
                    workflow_execution_id=workflow_execution_id,
                    lease_token=lease_token,
                    lease_expires_at=lease_expires_at,
                    lease_renewed_count=0,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if (res.rowcount or 0) == 1:
                if event.status == OutboxStatus.PROCESSING:
                    self.db.execute(
                        update(OutboxEvent)
                        .where(
                            OutboxEvent.id == event_id,
                            OutboxEvent.status == OutboxStatus.PROCESSING,
                        )
                        .values(
                            status=OutboxStatus.PROCESSED,
                            processed_at=now,
                            last_error=None,
                            locked_at=None,
                            lock_owner=None,
                            updated_at=now,
                        )
                    )
                self.db.commit()
                self.db.expire(msg)
                claimed = self.get_message(message_id)
                assert claimed is not None
                return claimed

            self.db.rollback()
        except Exception:
            self.db.rollback()
            raise

        refreshed = self.get_message(message_id)
        if not refreshed:
            raise NotFoundError("AIMessage not found")
        if refreshed.processing_status == ProcessingStatus.COMPLETED:
            raise AppException(
                "AIMessage is already completed",
                status_code=409,
                code="ALREADY_COMPLETED",
            )
        if refreshed.processing_status == ProcessingStatus.FAILED:
            raise AppException(
                "AIMessage has already failed",
                status_code=409,
                code="ALREADY_FAILED",
            )
        if refreshed.current_outbox_event_id != event_id:
            raise AppException(
                "OutboxEvent is stale for this AIMessage",
                status_code=409,
                code="STALE_OUTBOX_EVENT",
            )
        if refreshed.lease_expires_at is not None and self._as_utc(refreshed.lease_expires_at) <= now:
            raise AppException(
                "AIMessage lease has expired and is awaiting recovery",
                status_code=409,
                code="LEASE_EXPIRED_PENDING_RECOVERY",
            )
        if refreshed.lease_token is not None:
            if refreshed.workflow_execution_id == workflow_execution_id:
                raise AppException(
                    "AIMessage was already claimed by this workflow execution",
                    status_code=409,
                    code="DUPLICATE_EXECUTION_CLAIM",
                )
            raise AppException(
                "AIMessage already has an active lease",
                status_code=409,
                code="ACTIVE_LEASE",
            )
        raise AppException("AIMessage could not be claimed", status_code=409, code="CLAIM_CONFLICT")

    def renew_message_lease(
        self,
        conversation_id: str,
        message_id: str,
        event_id: str,
        workflow_execution_id: str,
        lease_token: str,
        lease_seconds: int,
        max_lease_renewals: int,
    ) -> AIMessage:
        """Atomically extend an active AIMessage lease without changing its lease_token."""
        conv = self.get_conversation(conversation_id)
        if not conv:
            raise NotFoundError("Conversation not found")
        if conv.status in (ConversationStatus.ARCHIVED, ConversationStatus.ESCALATED_TO_TICKET):
            raise ValidationError(f"Cannot renew lease in a {conv.status.value} conversation")

        msg = self.get_message(message_id)
        if not msg or msg.conversation_id != conversation_id:
            raise NotFoundError("AIMessage not found in this conversation")
        if msg.sender_type != MessageSenderType.USER:
            raise ValidationError("Only USER messages have processing leases")
        if not msg.requires_claim_lease:
            raise AppException(
                "Legacy message does not use claim leases",
                status_code=422,
                code="LEGACY_MESSAGE_NO_LEASE",
            )

        event = self.db.get(OutboxEvent, event_id)
        if not event:
            raise NotFoundError("OutboxEvent not found")
        if event.aggregate_type != "AI_MESSAGE" or event.aggregate_id != message_id:
            raise ValidationError("OutboxEvent does not match the target AIMessage")
        if msg.current_outbox_event_id != event_id:
            raise AppException(
                "OutboxEvent is stale for this AIMessage",
                status_code=409,
                code="STALE_OUTBOX_EVENT",
            )
        if event.status not in (OutboxStatus.PROCESSING, OutboxStatus.PROCESSED):
            raise AppException(
                f"OutboxEvent status '{event.status.value}' cannot be renewed",
                status_code=409,
                code="INVALID_OUTBOX_EVENT_STATUS",
            )

        now = datetime.now(timezone.utc)
        self._raise_if_not_renewable(
            msg,
            event_id=event_id,
            workflow_execution_id=workflow_execution_id,
            lease_token=lease_token,
            max_lease_renewals=max_lease_renewals,
            now=now,
        )

        expected_renew_count = msg.lease_renewed_count
        new_expires_at = now + timedelta(seconds=lease_seconds)

        try:
            res = self.db.execute(
                update(AIMessage)
                .where(
                    AIMessage.id == message_id,
                    AIMessage.conversation_id == conversation_id,
                    AIMessage.sender_type == MessageSenderType.USER,
                    AIMessage.requires_claim_lease.is_(True),
                    AIMessage.current_outbox_event_id == event_id,
                    AIMessage.processing_status == ProcessingStatus.PROCESSING,
                    AIMessage.workflow_execution_id == workflow_execution_id,
                    AIMessage.lease_token == lease_token,
                    AIMessage.lease_expires_at.is_not(None),
                    AIMessage.lease_expires_at > now,
                    AIMessage.lease_renewed_count == expected_renew_count,
                    AIMessage.lease_renewed_count < max_lease_renewals,
                )
                .values(
                    lease_expires_at=new_expires_at,
                    lease_renewed_count=expected_renew_count + 1,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if (res.rowcount or 0) == 1:
                self.db.commit()
                self.db.expire(msg)
                renewed = self.get_message(message_id)
                assert renewed is not None
                return renewed

            self.db.rollback()
        except Exception:
            self.db.rollback()
            raise

        refreshed = self.get_message(message_id)
        if not refreshed:
            raise NotFoundError("AIMessage not found")
        self._raise_if_not_renewable(
            refreshed,
            event_id=event_id,
            workflow_execution_id=workflow_execution_id,
            lease_token=lease_token,
            max_lease_renewals=max_lease_renewals,
            now=now,
        )
        raise AppException(
            "AIMessage lease was modified concurrently",
            status_code=409,
            code="LEASE_RENEWAL_CONFLICT",
        )

    def persist_agent1_result(
        self,
        *,
        conversation_id: str,
        message_id: str,
        event_id: str,
        workflow_execution_id: str,
        lease_token: str,
        is_sensitive: bool,
        primary_request_type: str | None = None,
        intent: str | None = None,
        intent_confidence: float | None = None,
        multiple_requests_detected: bool = False,
        needs_clarification: bool = False,
    ) -> tuple[AIMessage, bool, bool]:
        """Atomically persist Agent 1's sensitivity and summary into USER message metadata."""
        conv = self.get_conversation(conversation_id)
        if not conv:
            raise NotFoundError("Conversation not found")
        if conv.status in (ConversationStatus.ARCHIVED, ConversationStatus.ESCALATED_TO_TICKET):
            raise ValidationError(
                f"Cannot persist Agent 1 result in a {conv.status.value} conversation"
            )

        msg = self.get_message(message_id)
        if not msg or msg.conversation_id != conversation_id:
            raise NotFoundError("AIMessage not found in this conversation")
        if msg.sender_type != MessageSenderType.USER:
            raise ValidationError("Agent 1 result can only be persisted on USER messages")
        if not msg.requires_claim_lease:
            raise AppException(
                "Legacy message does not use claim leases",
                status_code=422,
                code="LEGACY_MESSAGE_NO_LEASE",
            )

        event = self.db.get(OutboxEvent, event_id)
        if not event:
            raise NotFoundError("OutboxEvent not found")
        if event.aggregate_type != "AI_MESSAGE" or event.aggregate_id != message_id:
            raise ValidationError("OutboxEvent does not match the target AIMessage")
        if msg.current_outbox_event_id != event_id:
            raise AppException(
                "OutboxEvent is stale for this AIMessage",
                status_code=409,
                code="STALE_OUTBOX_EVENT",
            )
        if event.status not in (OutboxStatus.PROCESSING, OutboxStatus.PROCESSED):
            raise AppException(
                f"OutboxEvent status '{event.status.value}' cannot accept Agent 1 result",
                status_code=409,
                code="INVALID_OUTBOX_EVENT_STATUS",
            )

        now = datetime.now(timezone.utc)
        self._raise_if_lease_not_active(
            msg,
            event_id=event_id,
            workflow_execution_id=workflow_execution_id,
            lease_token=lease_token,
            now=now,
        )

        existing_meta = dict(msg.analysis_metadata or {})
        existing_agent1 = existing_meta.get("agent1_result")
        if (
            isinstance(existing_agent1, dict)
            and existing_agent1.get("event_id") == event_id
            and existing_agent1.get("workflow_execution_id") == workflow_execution_id
        ):
            existing_sensitive = bool(existing_agent1.get("is_sensitive", False))
            effective_sensitive = existing_sensitive or bool(is_sensitive)
            if existing_sensitive or not effective_sensitive:
                return msg, existing_sensitive, True

        effective_sensitive = bool(is_sensitive)
        if isinstance(existing_agent1, dict):
            effective_sensitive = bool(existing_agent1.get("is_sensitive", False)) or effective_sensitive

        existing_meta["agent1_result"] = {
            "event_id": event_id,
            "workflow_execution_id": workflow_execution_id,
            "is_sensitive": effective_sensitive,
            "primary_request_type": primary_request_type,
            "intent": intent,
            "intent_confidence": intent_confidence,
            "multiple_requests_detected": bool(multiple_requests_detected),
            "needs_clarification": bool(needs_clarification),
            "persisted_at": now.isoformat(),
        }

        try:
            res = self.db.execute(
                update(AIMessage)
                .where(
                    AIMessage.id == message_id,
                    AIMessage.conversation_id == conversation_id,
                    AIMessage.sender_type == MessageSenderType.USER,
                    AIMessage.requires_claim_lease.is_(True),
                    AIMessage.current_outbox_event_id == event_id,
                    AIMessage.processing_status == ProcessingStatus.PROCESSING,
                    AIMessage.workflow_execution_id == workflow_execution_id,
                    AIMessage.lease_token == lease_token,
                    AIMessage.lease_expires_at.is_not(None),
                    AIMessage.lease_expires_at > now,
                )
                .values(
                    analysis_metadata=existing_meta,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False)
            )
            if (res.rowcount or 0) == 1:
                self.db.commit()
                self.db.expire(msg)
                updated = self.get_message(message_id)
                assert updated is not None
                return updated, effective_sensitive, False

            self.db.rollback()
        except Exception:
            self.db.rollback()
            raise

        refreshed = self.get_message(message_id)
        if not refreshed:
            raise NotFoundError("AIMessage not found")
        self._raise_if_lease_not_active(
            refreshed,
            event_id=event_id,
            workflow_execution_id=workflow_execution_id,
            lease_token=lease_token,
            now=now,
        )
        raise AppException(
            "AIMessage lease was modified concurrently",
            status_code=409,
            code="AGENT1_PERSIST_CONFLICT",
        )

    def assert_active_lease(
        self,
        msg: AIMessage,
        *,
        event_id: str,
        workflow_execution_id: str,
        lease_token: str,
        now: datetime | None = None,
    ) -> None:
        """Publicly verify that an AIMessage has an active matching processing lease."""
        self._raise_if_lease_not_active(
            msg,
            event_id=event_id,
            workflow_execution_id=workflow_execution_id,
            lease_token=lease_token,
            now=now or datetime.now(timezone.utc),
        )

    def _raise_if_lease_not_active(
        self,
        msg: AIMessage,
        *,
        event_id: str,
        workflow_execution_id: str,
        lease_token: str,
        now: datetime,
    ) -> None:
        if msg.processing_status == ProcessingStatus.COMPLETED:
            raise AppException("AIMessage is already completed", status_code=409, code="ALREADY_COMPLETED")
        if msg.processing_status == ProcessingStatus.FAILED:
            raise AppException("AIMessage has already failed", status_code=409, code="ALREADY_FAILED")
        if msg.processing_status != ProcessingStatus.PROCESSING or msg.lease_token is None:
            raise AppException("AIMessage is not actively claimed", status_code=409, code="MESSAGE_NOT_CLAIMED")
        if msg.current_outbox_event_id != event_id:
            raise AppException("OutboxEvent is stale for this AIMessage", status_code=409, code="STALE_OUTBOX_EVENT")
        if msg.workflow_execution_id != workflow_execution_id:
            raise AppException(
                "Workflow execution ID does not match active lease",
                status_code=409,
                code="EXECUTION_MISMATCH",
            )
        if not hmac.compare_digest(msg.lease_token, lease_token):
            raise AppException("Invalid lease token", status_code=409, code="INVALID_LEASE_TOKEN")
        if msg.lease_expires_at is None or self._as_utc(msg.lease_expires_at) <= now:
            raise AppException("AIMessage lease has expired", status_code=409, code="LEASE_EXPIRED")

    def get_chunks_with_documents(
        self, chunk_ids: list[str]
    ) -> dict[str, tuple[DocumentChunk, KnowledgeDocument]]:
        if not chunk_ids:
            return {}
        stmt = (
            select(DocumentChunk, KnowledgeDocument)
            .join(KnowledgeDocument, DocumentChunk.document_id == KnowledgeDocument.id)
            .where(DocumentChunk.id.in_(chunk_ids))
        )
        rows = self.db.execute(stmt).all()
        return {chunk.id: (chunk, doc) for chunk, doc in rows}

    def _raise_if_not_renewable(
        self,
        msg: AIMessage,
        *,
        event_id: str,
        workflow_execution_id: str,
        lease_token: str,
        max_lease_renewals: int,
        now: datetime,
    ) -> None:
        if msg.processing_status == ProcessingStatus.COMPLETED:
            raise AppException("AIMessage is already completed", status_code=409, code="ALREADY_COMPLETED")
        if msg.processing_status == ProcessingStatus.FAILED:
            raise AppException("AIMessage has already failed", status_code=409, code="ALREADY_FAILED")
        if msg.processing_status != ProcessingStatus.PROCESSING or msg.lease_token is None:
            raise AppException("AIMessage is not actively claimed", status_code=409, code="MESSAGE_NOT_CLAIMED")
        if msg.current_outbox_event_id != event_id:
            raise AppException("OutboxEvent is stale for this AIMessage", status_code=409, code="STALE_OUTBOX_EVENT")
        if msg.workflow_execution_id != workflow_execution_id:
            raise AppException(
                "Workflow execution ID does not match active lease",
                status_code=409,
                code="EXECUTION_MISMATCH",
            )
        if not hmac.compare_digest(msg.lease_token, lease_token):
            raise AppException("Invalid lease token", status_code=409, code="INVALID_LEASE_TOKEN")
        if msg.lease_expires_at is None or self._as_utc(msg.lease_expires_at) <= now:
            raise AppException("AIMessage lease has expired", status_code=409, code="LEASE_EXPIRED")
        if msg.lease_renewed_count >= max_lease_renewals:
            raise AppException(
                "Maximum lease renewals reached",
                status_code=409,
                code="MAX_LEASE_RENEWALS_REACHED",
            )

    def get_draft(self, draft_id: str) -> TicketDraft | None:
        return self.db.get(TicketDraft, draft_id)

    def get_draft_by_source_message(self, source_message_id: str) -> TicketDraft | None:
        stmt = select(TicketDraft).where(TicketDraft.source_message_id == source_message_id)
        return self.db.scalar(stmt)

    def list_drafts(self, conversation_id: str) -> list[TicketDraft]:
        stmt = (
            select(TicketDraft)
            .where(TicketDraft.conversation_id == conversation_id)
            .order_by(TicketDraft.created_at.desc())
        )
        return list(self.db.scalars(stmt).all())

    def save_draft(self, draft: TicketDraft) -> TicketDraft:
        self.db.add(draft)
        self.db.commit()
        self.db.refresh(draft)
        return draft
