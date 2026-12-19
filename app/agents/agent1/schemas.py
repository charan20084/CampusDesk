from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator

from app.modules.ai_conversations.models import ConversationStatus
from app.modules.ai_conversations.schemas import (
    AICallbackRequest,
    ContextMessageItem,
    ContextRequester,
    PendingClarificationContext,
)
from app.modules.departments.schemas import TaxonomyResponse

ExtractedFieldValue = str | int | float | bool | list[str] | None


class Agent1CurrentMessage(BaseModel):
    message_id: str = Field(..., min_length=1, max_length=36)
    content: str = Field(..., min_length=1)


class Agent1Input(BaseModel):
    contract_version: str = "1.0"
    event_id: str = Field(..., min_length=1, max_length=36)
    idempotency_key: str = Field(..., min_length=1, max_length=64)
    conversation_id: str = Field(..., min_length=1, max_length=36)
    message_id: str = Field(..., min_length=1, max_length=36)
    conversation_status: ConversationStatus
    requester: ContextRequester
    current_message: Agent1CurrentMessage
    original_user_request: str | None = None
    conversation_history: list[ContextMessageItem] = Field(default_factory=list)
    pending_clarification: PendingClarificationContext
    taxonomy: TaxonomyResponse


class Agent1ExtractedFieldPair(BaseModel):
    key: str = Field(..., min_length=1, max_length=64)
    value: ExtractedFieldValue


class Agent1StructuredOutput(BaseModel):
    """Raw structured output expected from Gemini before normalization."""

    primary_request_type: str
    intent: str | None = Field(default=None, max_length=100)
    intent_confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    extracted_fields: list[Agent1ExtractedFieldPair] | dict[str, ExtractedFieldValue] | None = None
    multiple_requests_detected: bool = False
    needs_clarification: bool = False
    clarification_questions: list[str] | None = Field(default=None, max_length=5)
    missing_information: list[str] | None = Field(default=None, max_length=10)
    is_sensitive: bool = False
    recommended_category_code: str | None = None
    recommended_department_code: str | None = None


class Agent1NormalizedOutput(BaseModel):
    """Validated, callback-compatible Agent 1 output (excludes Agent 2 & envelope fields)."""

    primary_request_type: str
    intent: str | None = Field(default=None, max_length=100)
    intent_confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    extracted_fields: dict[str, ExtractedFieldValue] | None = None
    multiple_requests_detected: bool = False
    needs_clarification: bool = False
    clarification_questions: list[str] | None = Field(default=None, max_length=5)
    missing_information: list[str] | None = Field(default=None, max_length=10)
    is_sensitive: bool = False
    recommended_category_code: str | None = None
    recommended_department_code: str | None = None

    @field_validator("primary_request_type")
    @classmethod
    def validate_primary_request_type(cls, v: str) -> str:
        validated = AICallbackRequest.validate_primary_request_type(v)
        assert validated is not None
        return validated

    @field_validator("extracted_fields")
    @classmethod
    def validate_extracted_fields(
        cls, v: dict[str, ExtractedFieldValue] | None
    ) -> dict[str, ExtractedFieldValue] | None:
        return AICallbackRequest.validate_extracted_fields(v)

    @field_validator("clarification_questions")
    @classmethod
    def validate_clarification_questions(cls, v: list[str] | None) -> list[str] | None:
        return AICallbackRequest.validate_clarification_questions(v)

    @field_validator("missing_information")
    @classmethod
    def validate_missing_information(cls, v: list[str] | None) -> list[str] | None:
        return AICallbackRequest.validate_missing_information(v)

    @model_validator(mode="after")
    def validate_clarification_invariants(self) -> Agent1NormalizedOutput:
        if self.multiple_requests_detected and not self.needs_clarification:
            raise ValueError("needs_clarification must be true when multiple_requests_detected is true")
        if self.needs_clarification:
            if not self.clarification_questions or len(self.clarification_questions) == 0:
                raise ValueError(
                    "At least one clarification question is required when needs_clarification is true"
                )
        return self
