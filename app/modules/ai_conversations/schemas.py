from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

from app.modules.ai_conversations.models import (
    ConversationStatus,
    MessageSenderType,
    ProcessingStatus,
    TicketDraftStatus,
)


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    title: str | None
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime


class SendMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=5000)


class AIMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    sender_type: MessageSenderType
    content: str
    processing_status: ProcessingStatus
    workflow_execution_id: str | None
    parent_message_id: str | None
    source_references: list[dict] | None
    analysis_metadata: dict | None
    error_message: str | None
    created_at: datetime


class MessageQueuedResponse(BaseModel):
    conversation_id: str
    message_id: str
    processing_status: ProcessingStatus


class SourceReference(BaseModel):
    document_id: str
    title: str | None = None
    chunk_index: int | None = None
    excerpt: str | None = None


class AICallbackRequest(BaseModel):
    message_id: str
    workflow_execution_id: str = Field(..., min_length=1, max_length=128)
    processing_status: ProcessingStatus
    assistant_reply: str | None = None
    source_references: list[SourceReference] | None = None
    intent: str | None = None
    requires_human_intervention: bool = False
    is_sensitive: bool = False
    recommended_category_code: str | None = None
    recommended_department_code: str | None = None
    proposed_title: str | None = None
    proposed_description: str | None = None
    missing_information: list[str] | None = None
    error_message: str | None = None


class TicketDraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    source_message_id: str
    user_id: str
    proposed_title: str
    proposed_description: str
    recommended_category_id: str | None
    recommended_department_id: str | None
    is_sensitive: bool
    status: TicketDraftStatus
    confirmed_ticket_id: str | None
    created_at: datetime


class ConfirmTicketDraftRequest(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, min_length=5)
    category_id: str | None = None
    priority: str | None = Field(default=None, pattern="^(LOW|MEDIUM|HIGH|URGENT)$")
