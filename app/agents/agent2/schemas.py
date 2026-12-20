from __future__ import annotations

import enum
from pydantic import BaseModel, Field, field_validator, model_validator

from app.agents.agent1.schemas import Agent1NormalizedOutput
from app.modules.ai_conversations.models import ProcessingStatus
from app.modules.ai_conversations.schemas import (
    AICallbackRequest,
    ContextMessageItem,
    ContextRequester,
    SourceReference,
)
from app.modules.departments.schemas import TaxonomyResponse
from app.modules.knowledge.schemas import KnowledgeSearchHit


class RetrievalOutcome(str, enum.Enum):
    HITS_FOUND = "HITS_FOUND"
    ZERO_HITS = "ZERO_HITS"
    INSUFFICIENT_RELEVANT_EVIDENCE = "INSUFFICIENT_RELEVANT_EVIDENCE"
    CONFLICTING_EVIDENCE = "CONFLICTING_EVIDENCE"
    INFRASTRUCTURE_FAILURE = "INFRASTRUCTURE_FAILURE"


class Agent2AnswerStatus(str, enum.Enum):
    ANSWERABLE = "ANSWERABLE"
    PARTIALLY_ANSWERABLE = "PARTIALLY_ANSWERABLE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    NO_KNOWLEDGE_FOUND = "NO_KNOWLEDGE_FOUND"
    CONFLICTING_EVIDENCE = "CONFLICTING_EVIDENCE"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    HUMAN_ESCALATION = "HUMAN_ESCALATION"
    CONFIDENTIAL_ROUTE_REQUIRED = "CONFIDENTIAL_ROUTE_REQUIRED"
    RETRIEVAL_FAILED = "RETRIEVAL_FAILED"


class EvidenceSufficiency(str, enum.Enum):
    SUFFICIENT = "SUFFICIENT"
    PARTIAL = "PARTIAL"
    INSUFFICIENT = "INSUFFICIENT"
    NONE = "NONE"
    CONFLICTING = "CONFLICTING"
    NOT_APPLICABLE = "NOT_APPLICABLE"


AGENT2_TO_CALLBACK_ANSWER_STATUS: dict[Agent2AnswerStatus, str] = {
    Agent2AnswerStatus.ANSWERABLE: "ANSWERED",
    Agent2AnswerStatus.PARTIALLY_ANSWERABLE: "ANSWERED",
    Agent2AnswerStatus.INSUFFICIENT_EVIDENCE: "INSUFFICIENT_EVIDENCE",
    Agent2AnswerStatus.NO_KNOWLEDGE_FOUND: "INSUFFICIENT_EVIDENCE",
    Agent2AnswerStatus.OUT_OF_SCOPE: "INSUFFICIENT_EVIDENCE",
    Agent2AnswerStatus.CLARIFICATION_REQUIRED: "INSUFFICIENT_EVIDENCE",
    Agent2AnswerStatus.CONFLICTING_EVIDENCE: "CONFLICTING_EVIDENCE",
    Agent2AnswerStatus.HUMAN_ESCALATION: "ESCALATE_TO_TICKET",
    Agent2AnswerStatus.CONFIDENTIAL_ROUTE_REQUIRED: "CONFIDENTIAL_ROUTE_UNAVAILABLE",
    Agent2AnswerStatus.RETRIEVAL_FAILED: "INSUFFICIENT_EVIDENCE",
}


class Agent2RetrievalContext(BaseModel):
    outcome: RetrievalOutcome
    query: str | None = Field(default=None, max_length=2000)
    hits: list[KnowledgeSearchHit] = Field(default_factory=list, max_length=20)
    retrieval_receipt: str | None = Field(default=None, max_length=16384)
    error_code: str | None = Field(default=None, max_length=64)
    error_message: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_retrieval_state(self) -> Agent2RetrievalContext:
        if self.outcome == RetrievalOutcome.INFRASTRUCTURE_FAILURE:
            if self.hits or self.retrieval_receipt is not None:
                raise ValueError(
                    "INFRASTRUCTURE_FAILURE retrieval cannot carry hits or a retrieval_receipt"
                )
        elif self.outcome == RetrievalOutcome.ZERO_HITS:
            if self.hits:
                raise ValueError("ZERO_HITS retrieval must not carry hits")
        elif self.outcome in (
            RetrievalOutcome.HITS_FOUND,
            RetrievalOutcome.CONFLICTING_EVIDENCE,
        ):
            if not self.hits:
                raise ValueError(f"{self.outcome.value} retrieval requires at least one hit")
        return self


class Agent2ModelRetrievalHit(BaseModel):
    """Allowlisted retrieval hit fields visible to the LLM (excludes internal metadata)."""

    chunk_id: str
    document_id: str
    document_title: str
    document_type: str
    version: int
    chunk_index: int
    content: str
    similarity_score: float


class Agent2ModelRetrievalContext(BaseModel):
    """Allowlisted retrieval context visible to the LLM (excludes retrieval_receipt)."""

    outcome: RetrievalOutcome
    query: str | None = None
    hits: list[Agent2ModelRetrievalHit] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None


class Agent2ModelPayload(BaseModel):
    """Allowlisted model-visible input payload (excludes lease_token, retrieval_receipt, and execution IDs)."""

    contract_version: str
    conversation_id: str
    message_id: str
    requester: ContextRequester
    original_user_request: str
    conversation_history: list[ContextMessageItem] = Field(default_factory=list)
    agent1_output: Agent1NormalizedOutput
    taxonomy: TaxonomyResponse
    retrieval: Agent2ModelRetrievalContext


class Agent2Input(BaseModel):
    contract_version: str = "2.0"
    conversation_id: str = Field(..., min_length=1, max_length=36)
    message_id: str = Field(..., min_length=1, max_length=36)
    event_id: str = Field(..., min_length=1, max_length=36)
    workflow_execution_id: str = Field(..., min_length=1, max_length=128)
    lease_token: str | None = Field(default=None, min_length=1, max_length=64)
    requester: ContextRequester
    original_user_request: str = Field(..., min_length=1)
    conversation_history: list[ContextMessageItem] = Field(default_factory=list)
    agent1_output: Agent1NormalizedOutput
    taxonomy: TaxonomyResponse
    retrieval: Agent2RetrievalContext

    def to_model_payload(self) -> Agent2ModelPayload:
        """Build an allowlisted model-visible payload without security tokens or receipts."""
        return Agent2ModelPayload(
            contract_version=self.contract_version,
            conversation_id=self.conversation_id,
            message_id=self.message_id,
            requester=self.requester,
            original_user_request=self.original_user_request,
            conversation_history=self.conversation_history,
            agent1_output=self.agent1_output,
            taxonomy=self.taxonomy,
            retrieval=Agent2ModelRetrievalContext(
                outcome=self.retrieval.outcome,
                query=self.retrieval.query,
                hits=[
                    Agent2ModelRetrievalHit(
                        chunk_id=h.chunk_id,
                        document_id=h.document_id,
                        document_title=h.document_title,
                        document_type=h.document_type,
                        version=h.version,
                        chunk_index=h.chunk_index,
                        content=h.content,
                        similarity_score=h.similarity_score,
                    )
                    for h in self.retrieval.hits
                ],
                error_code=self.retrieval.error_code,
                error_message=self.retrieval.error_message,
            ),
        )


class Agent2CitationSelection(BaseModel):
    """Model-selectable citation reference; metadata is always resolved from retrieval hits."""

    chunk_id: str = Field(..., min_length=1, max_length=36)
    excerpt: str | None = Field(default=None, max_length=2000)


class Agent2StructuredOutput(BaseModel):
    """Raw structured output expected from Gemini before deterministic normalization."""

    answer_status: Agent2AnswerStatus
    can_answer: bool
    evidence_sufficiency: EvidenceSufficiency
    evidence_confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    evidence_conflict_detected: bool = False

    assistant_reply: str | None = None
    needs_clarification: bool = False
    clarification_questions: list[str] | None = Field(default=None, max_length=5)
    missing_information: list[str] | None = Field(default=None, max_length=10)

    requires_human_intervention: bool = False
    is_sensitive: bool = False

    recommended_category_code: str | None = None
    recommended_department_code: str | None = None

    proposed_title: str | None = Field(default=None, max_length=200)
    proposed_description: str | None = None
    proposed_priority: str | None = Field(default=None, pattern="^(LOW|MEDIUM|HIGH|URGENT)$")

    citations: list[Agent2CitationSelection] = Field(default_factory=list, max_length=20)
    conflicting_document_ids: list[str] | None = Field(default=None, max_length=20)


class Agent2NormalizedOutput(BaseModel):
    """Validated, provenance-enriched Agent 2 output compatible with AICallbackRequest."""

    answer_status: Agent2AnswerStatus
    can_answer: bool
    evidence_sufficiency: EvidenceSufficiency
    evidence_confidence: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    evidence_conflict_detected: bool = False

    assistant_reply: str | None = None
    needs_clarification: bool = False
    clarification_questions: list[str] | None = Field(default=None, max_length=5)
    missing_information: list[str] | None = Field(default=None, max_length=10)

    requires_human_intervention: bool = False
    is_sensitive: bool = False

    recommended_category_code: str | None = None
    recommended_department_code: str | None = None

    proposed_title: str | None = Field(default=None, max_length=200)
    proposed_description: str | None = None
    proposed_priority: str | None = Field(default=None, pattern="^(LOW|MEDIUM|HIGH|URGENT)$")

    source_references: list[SourceReference] = Field(default_factory=list, max_length=20)
    conflicting_document_ids: list[str] | None = Field(default=None, max_length=20)

    @field_validator("clarification_questions")
    @classmethod
    def validate_clarification_questions(cls, v: list[str] | None) -> list[str] | None:
        return AICallbackRequest.validate_clarification_questions(v)

    @field_validator("missing_information")
    @classmethod
    def validate_missing_information(cls, v: list[str] | None) -> list[str] | None:
        return AICallbackRequest.validate_missing_information(v)

    def to_callback_request(self, agent2_input: Agent2Input) -> AICallbackRequest:
        """Map Agent 2 normalized output onto the flat Phase 5.2A AICallbackRequest contract."""
        if self.answer_status == Agent2AnswerStatus.RETRIEVAL_FAILED:
            return AICallbackRequest(
                message_id=agent2_input.message_id,
                event_id=agent2_input.event_id,
                workflow_execution_id=agent2_input.workflow_execution_id,
                lease_token=agent2_input.lease_token,
                processing_status=ProcessingStatus.FAILED,
                error_message=agent2_input.retrieval.error_message
                or "Knowledge retrieval infrastructure failure",
            )

        callback_answer_status = AGENT2_TO_CALLBACK_ANSWER_STATUS[self.answer_status]
        if (
            self.answer_status == Agent2AnswerStatus.CONFIDENTIAL_ROUTE_REQUIRED
            and self.requires_human_intervention
            and self.recommended_category_code is not None
        ):
            callback_answer_status = "ESCALATE_TO_TICKET"

        return AICallbackRequest(
            message_id=agent2_input.message_id,
            event_id=agent2_input.event_id,
            workflow_execution_id=agent2_input.workflow_execution_id,
            lease_token=agent2_input.lease_token,
            processing_status=ProcessingStatus.COMPLETED,
            assistant_reply=self.assistant_reply,
            source_references=self.source_references or None,
            retrieval_receipt=(
                agent2_input.retrieval.retrieval_receipt if self.source_references else None
            ),
            intent=agent2_input.agent1_output.intent,
            primary_request_type=agent2_input.agent1_output.primary_request_type,
            intent_confidence=agent2_input.agent1_output.intent_confidence,
            extracted_fields=agent2_input.agent1_output.extracted_fields,
            multiple_requests_detected=agent2_input.agent1_output.multiple_requests_detected,
            needs_clarification=self.needs_clarification,
            clarification_questions=self.clarification_questions,
            requires_human_intervention=self.requires_human_intervention,
            is_sensitive=self.is_sensitive,
            answer_status=callback_answer_status,
            can_answer=self.can_answer,
            evidence_sufficiency=self.evidence_sufficiency.value,
            evidence_confidence=self.evidence_confidence,
            evidence_conflict_detected=self.evidence_conflict_detected,
            conflicting_document_ids=self.conflicting_document_ids,
            proposed_priority=self.proposed_priority,
            recommended_category_code=self.recommended_category_code,
            recommended_department_code=self.recommended_department_code,
            proposed_title=self.proposed_title,
            proposed_description=self.proposed_description,
            missing_information=self.missing_information,
        )
