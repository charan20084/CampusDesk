from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.ai_conversations.models import AIConversation, AIMessage, MessageSenderType, TicketDraft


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

    def list_messages(self, conversation_id: str) -> list[AIMessage]:
        stmt = (
            select(AIMessage)
            .where(AIMessage.conversation_id == conversation_id)
            .order_by(AIMessage.created_at.asc())
        )
        return list(self.db.scalars(stmt).all())

    def save_message(self, msg: AIMessage) -> AIMessage:
        self.db.add(msg)
        self.db.commit()
        self.db.refresh(msg)
        return msg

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
