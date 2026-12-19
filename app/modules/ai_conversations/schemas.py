from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
    needs_clarification: bool = False
    clarification_questions: list[str] | None = Field(default=None, max_length=5)
    requires_human_intervention: bool = False
    is_sensitive: bool = False
    recommended_category_code: str | None = None
    recommended_department_code: str | None = None
    proposed_title: str | None = None
    proposed_description: str | None = None
    missing_information: list[str] | None = Field(default=None, max_length=10)
    error_message: str | None = None

    @field_validator("clarification_questions")
    @classmethod
    def validate_clarification_questions(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        cleaned: list[str] = []
        for item in v:
            s = item.strip()
            if not s:
                raise ValueError("clarification_questions must not contain empty items")
            if len(s) > 300:
                raise ValueError("Each clarification question must be at most 300 characters")
            cleaned.append(s)
        return cleaned

    @field_validator("missing_information")
    @classmethod
    def validate_missing_information(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        cleaned: list[str] = []
        for item in v:
            s = item.strip()
            if not s:
                raise ValueError("missing_information must not contain empty items")
            if len(s) > 100:
                raise ValueError("Each missing_information item must be at most 100 characters")
            cleaned.append(s)
        return cleaned

    @model_validator(mode="after")
    def validate_clarification_requirements(self) -> AICallbackRequest:
        if self.processing_status == ProcessingStatus.COMPLETED and self.needs_clarification:
            if not (self.assistant_reply and self.assistant_reply.strip()):
                raise ValueError("assistant_reply is required when needs_clarification is true")
            if not self.clarification_questions or len(self.clarification_questions) == 0:
                raise ValueError(
                    "At least one clarification question is required when needs_clarification is true"
                )
        return self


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


class ContextRequester(BaseModel):
    user_id: str
    role: str


class ContextMessageItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sender_type: MessageSenderType
    content: str
    processing_status: ProcessingStatus
    analysis_metadata: dict | None
    created_at: datetime


class PendingClarificationContext(BaseModel):
    is_awaiting_clarification: bool
    clarification_questions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class ConversationContextResponse(BaseModel):
    conversation_id: str
    status: ConversationStatus
    requester: ContextRequester
    original_user_request: str | None
    messages: list[ContextMessageItem]
    pending_clarification: PendingClarificationContext
    ticket_draft: TicketDraftResponse | None = None
