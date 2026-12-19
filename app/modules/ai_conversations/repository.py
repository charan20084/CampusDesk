from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import ValidationError
from app.core.outbox.models import OutboxEvent
from app.modules.ai_conversations.models import (
    AIConversation,
    AIMessage,
    ConversationStatus,
    MessageSenderType,
    ProcessingStatus,
    TicketDraft,
    TicketDraftStatus,
)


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
    ) -> bool:
        now = datetime.now(timezone.utc)
        res = self.db.execute(
            update(AIMessage)
            .where(
                AIMessage.id == message_id,
                AIMessage.processing_status.in_(
                    [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]
                ),
            )
            .values(
                processing_status=ProcessingStatus.FAILED,
                workflow_execution_id=workflow_execution_id,
                error_message=error_message,
                updated_at=now,
            )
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
    ) -> tuple[bool, AIMessage | None]:
        """Atomically claim COMPLETED transition, insert assistant reply/draft, and update conversation."""
        now = datetime.now(timezone.utc)
        try:
            msg_res = self.db.execute(
                update(AIMessage)
                .where(
                    AIMessage.id == user_message_id,
                    AIMessage.processing_status.in_(
                        [ProcessingStatus.PENDING, ProcessingStatus.PROCESSING]
                    ),
                )
                .values(
                    processing_status=ProcessingStatus.COMPLETED,
                    workflow_execution_id=workflow_execution_id,
                    error_message=None,
                    updated_at=now,
                )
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

    def mark_message_processing_if_pending(self, message_id: str) -> bool:
        stmt = (
            update(AIMessage)
            .where(
                AIMessage.id == message_id,
                AIMessage.processing_status == ProcessingStatus.PENDING,
            )
            .values(processing_status=ProcessingStatus.PROCESSING)
        )
        res = self.db.execute(stmt)
        self.db.commit()
        return (res.rowcount or 0) == 1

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
