from __future__ import annotations

from datetime import datetime
import json
import math
import re
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.ai_conversations.models import (
    ConversationStatus,
    MessageSenderType,
    ProcessingStatus,
    TicketDraftStatus,
)
from app.modules.departments.service import ALLOWED_PRIMARY_REQUEST_TYPE_CODES

_EXTRACTED_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DISALLOWED_EXTRACTED_KEYS = frozenset(
    {
        "role",
        "user_id",
        "requester_id",
        "created_by",
        "assigned_staff_id",
        "is_active",
        "password",
        "password_hash",
        "token",
        "chain_of_thought",
        "reasoning",
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "id_token",
        "secret_key",
        "client_secret",
        "private_key",
        "system_prompt",
        "raw_prompt",
        "thought_process",
        "internal_reasoning",
    }
)
_DISALLOWED_EXTRACTED_TOKENS = frozenset(
    {
        "thought",
        "thoughts",
        "cot",
        "reasoning",
        "rationale",
        "prompt",
        "password",
        "secret",
        "secrets",
        "token",
        "tokens",
        "jwt",
        "credential",
        "credentials",
        "auth",
        "apikey",
    }
)
_MAX_EXTRACTED_FIELDS_BYTES = 4096


def _normalize_extracted_key(key: str) -> tuple[str, set[str]]:
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).lower().replace("-", "_")
    tokens = {part for part in snake.split("_") if part}
    return snake, tokens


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


class PublicAIMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    conversation_id: str
    sender_type: MessageSenderType
    content: str
    processing_status: ProcessingStatus
    parent_message_id: str | None
    source_references: list[dict] | None
    error_message: str | None
    created_at: datetime


class MessageQueuedResponse(BaseModel):
    conversation_id: str
    message_id: str
    processing_status: ProcessingStatus


class SourceReference(BaseModel):
    chunk_id: str | None = Field(default=None, min_length=1, max_length=36)
    document_id: str = Field(..., min_length=1, max_length=36)
    title: str | None = Field(default=None, max_length=255)
    chunk_index: int | None = Field(default=None, ge=0)
    source_uri: str | None = Field(default=None, max_length=500)
    version: int | None = Field(default=None, ge=1)
    similarity_score: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    excerpt: str | None = Field(default=None, max_length=2000)


ALLOWED_ANSWER_STATUS_CODES = frozenset(
    {
        "ANSWERED",
        "INSUFFICIENT_EVIDENCE",
        "CONFLICTING_EVIDENCE",
        "ESCALATE_TO_TICKET",
        "CONFIDENTIAL_ROUTE_UNAVAILABLE",
    }
)


class Agent1ResultPersistRequest(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=36)
    workflow_execution_id: str = Field(..., min_length=1, max_length=128)
    lease_token: str = Field(..., min_length=1, max_length=64)
    is_sensitive: bool
    primary_request_type: str | None = None
    intent: str | None = Field(default=None, max_length=100)
    intent_confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    multiple_requests_detected: bool = False
    needs_clarification: bool = False

    @field_validator("event_id", "workflow_execution_id", "lease_token")
    @classmethod
    def validate_non_blank_identifiers(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Identifier must not be blank or whitespace-only")
        return stripped

    @field_validator("primary_request_type")
    @classmethod
    def validate_primary_request_type(cls, v: str | None) -> str | None:
        if v is None:
            return None
        normalized = v.strip().upper()
        if normalized not in ALLOWED_PRIMARY_REQUEST_TYPE_CODES:
            raise ValueError(
                f"Invalid primary_request_type '{v}'. Allowed: {sorted(ALLOWED_PRIMARY_REQUEST_TYPE_CODES)}"
            )
        return normalized


class Agent1ResultPersistResponse(BaseModel):
    message_id: str
    conversation_id: str
    event_id: str
    workflow_execution_id: str
    persisted_is_sensitive: bool
    already_persisted: bool


class AICallbackRequest(BaseModel):
    message_id: str
    event_id: str | None = Field(default=None, min_length=1, max_length=36)
    workflow_execution_id: str = Field(..., min_length=1, max_length=128)
    lease_token: str | None = Field(default=None, min_length=1, max_length=64)
    processing_status: ProcessingStatus
    assistant_reply: str | None = None
    source_references: list[SourceReference] | None = Field(default=None, max_length=20)
    retrieval_receipt: str | None = Field(default=None, max_length=16384)
    intent: str | None = Field(default=None, max_length=100)
    primary_request_type: str | None = None
    intent_confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    extracted_fields: dict[str, str | int | float | bool | list[str] | None] | None = None
    multiple_requests_detected: bool = False
    needs_clarification: bool = False
    clarification_questions: list[str] | None = Field(default=None, max_length=5)
    requires_human_intervention: bool = False
    is_sensitive: bool = False
    answer_status: str | None = None
    can_answer: bool | None = None
    evidence_sufficiency: str | None = Field(default=None, max_length=40)
    evidence_confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    evidence_conflict_detected: bool = False
    conflicting_document_ids: list[str] | None = Field(default=None, max_length=20)
    proposed_priority: str | None = Field(default=None, pattern="^(LOW|MEDIUM|HIGH|URGENT)$")
    recommended_category_code: str | None = None
    recommended_department_code: str | None = None
    proposed_title: str | None = None
    proposed_description: str | None = None
    missing_information: list[str] | None = Field(default=None, max_length=10)
    error_message: str | None = None

    @field_validator("workflow_execution_id", "event_id", "lease_token")
    @classmethod
    def validate_non_blank_identifiers(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.strip()
        if not stripped:
            raise ValueError("Identifier must not be blank or whitespace-only")
        return stripped

    @field_validator("primary_request_type")
    @classmethod
    def validate_primary_request_type(cls, v: str | None) -> str | None:
        if v is None:
            return None
        normalized = v.strip().upper()
        if normalized not in ALLOWED_PRIMARY_REQUEST_TYPE_CODES:
            raise ValueError(
                f"Invalid primary_request_type '{v}'. Allowed: {sorted(ALLOWED_PRIMARY_REQUEST_TYPE_CODES)}"
            )
        return normalized

    @field_validator("answer_status")
    @classmethod
    def validate_answer_status(cls, v: str | None) -> str | None:
        if v is None:
            return None
        normalized = v.strip().upper()
        if normalized not in ALLOWED_ANSWER_STATUS_CODES:
            raise ValueError(
                f"Invalid answer_status '{v}'. Allowed: {sorted(ALLOWED_ANSWER_STATUS_CODES)}"
            )
        return normalized

    @field_validator("extracted_fields")
    @classmethod
    def validate_extracted_fields(
        cls,
        v: dict[str, str | int | float | bool | list[str] | None] | None,
    ) -> dict[str, str | int | float | bool | list[str] | None] | None:
        if v is None:
            return None
        if len(v) > 15:
            raise ValueError("extracted_fields may contain at most 15 keys")
        cleaned: dict[str, str | int | float | bool | list[str] | None] = {}
        for k, val in v.items():
            if not _EXTRACTED_KEY_RE.match(k):
                raise ValueError(f"Invalid extracted_fields key '{k}'")
            normalized_key, key_tokens = _normalize_extracted_key(k)
            if (
                normalized_key in _DISALLOWED_EXTRACTED_KEYS
                or not key_tokens.isdisjoint(_DISALLOWED_EXTRACTED_TOKENS)
            ):
                raise ValueError(f"Disallowed extracted_fields key '{k}'")
            if isinstance(val, str):
                s = val.strip()
                if len(s) > 300:
                    raise ValueError(f"extracted_fields['{k}'] exceeds 300 characters")
                cleaned[k] = s
            elif isinstance(val, float):
                if not math.isfinite(val):
                    raise ValueError(f"extracted_fields['{k}'] must be a finite number")
                cleaned[k] = val
            elif isinstance(val, list):
                if len(val) > 10:
                    raise ValueError(f"extracted_fields['{k}'] list exceeds 10 items")
                items: list[str] = []
                for item in val:
                    s_item = str(item).strip()
                    if len(s_item) > 100:
                        raise ValueError(f"extracted_fields['{k}'] item exceeds 100 characters")
                    items.append(s_item)
                cleaned[k] = items
            else:
                cleaned[k] = val
        serialized_size = len(
            json.dumps(cleaned, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        )
        if serialized_size > _MAX_EXTRACTED_FIELDS_BYTES:
            raise ValueError(
                f"extracted_fields serialized payload exceeds {_MAX_EXTRACTED_FIELDS_BYTES} bytes"
            )
        return cleaned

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
    clarification_attempt_count: int = 0
    clarification_questions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


class ConversationContextResponse(BaseModel):
    conversation_id: str
    status: ConversationStatus
    requester: ContextRequester
    original_user_request: str | None
    messages: list[ContextMessageItem]
    pending_clarification: PendingClarificationContext
    ticket_draft: TicketDraftResponse | None


class MessageClaimRequest(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=36)
    workflow_execution_id: str = Field(..., min_length=1, max_length=128)


class MessageClaimResponse(BaseModel):
    message_id: str
    conversation_id: str
    workflow_execution_id: str
    lease_token: str
    lease_expires_at: datetime
    processing_status: ProcessingStatus


class MessageRenewRequest(BaseModel):
    event_id: str = Field(..., min_length=1, max_length=36)
    workflow_execution_id: str = Field(..., min_length=1, max_length=128)
    lease_token: str = Field(..., min_length=1, max_length=64)


class MessageRenewResponse(BaseModel):
    message_id: str
    conversation_id: str
    workflow_execution_id: str
    lease_expires_at: datetime
    lease_renewed_count: int
    processing_status: ProcessingStatus = None
