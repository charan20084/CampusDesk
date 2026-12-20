from __future__ import annotations

from datetime import datetime, timezone
import logging
import math

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.agents.agent1.provider import (
    Agent1ConfigurationError,
    Agent1InvalidResponseError,
    Agent1Provider,
    Agent1ProviderError,
    Agent1RateLimitError,
    Agent1TimeoutError,
    Agent1TransientError,
    GeminiAgent1Provider,
)
from app.agents.agent1.schemas import Agent1Input, Agent1NormalizedOutput
from app.agents.agent2.provider import (
    Agent2ConfigurationError,
    Agent2InvalidResponseError,
    Agent2Provider,
    Agent2ProviderError,
    Agent2RateLimitError,
    Agent2TimeoutError,
    Agent2TransientError,
    GeminiAgent2Provider,
)
from app.agents.agent2.schemas import Agent2Input, Agent2NormalizedOutput, RetrievalOutcome
from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import verify_n8n_request
from app.core.exceptions import AppException, NotFoundError, ValidationError
from app.core.outbox.models import OutboxEvent
from app.core.security import verify_retrieval_receipt
from app.modules.ai_conversations.models import ConversationStatus, MessageSenderType
from app.modules.ai_conversations.repository import ConversationRepository

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Internal Agents"])


def get_agent1_provider() -> Agent1Provider:
    """Dependency factory for Agent 1 provider."""
    return GeminiAgent1Provider()


def get_agent2_provider() -> Agent2Provider:
    """Dependency factory for Agent 2 provider."""
    return GeminiAgent2Provider()


def _raise_agent1_http_error(exc: Agent1ProviderError) -> None:
    if isinstance(exc, Agent1ConfigurationError):
        raise AppException(
            "Agent 1 provider configuration error",
            status_code=500,
            code="AGENT1_CONFIGURATION_ERROR",
        ) from exc
    if isinstance(exc, Agent1RateLimitError):
        raise AppException(
            "Agent 1 provider rate limit exceeded",
            status_code=503,
            code="AGENT1_RATE_LIMITED",
        ) from exc
    if isinstance(exc, Agent1TimeoutError):
        raise AppException(
            "Agent 1 provider request timed out",
            status_code=504,
            code="AGENT1_TIMEOUT",
        ) from exc
    if isinstance(exc, Agent1InvalidResponseError):
        raise AppException(
            "Agent 1 returned invalid structured output",
            status_code=502,
            code="AGENT1_INVALID_OUTPUT",
        ) from exc
    if isinstance(exc, Agent1TransientError):
        raise AppException(
            "Agent 1 provider transient failure",
            status_code=502,
            code="AGENT1_TRANSIENT_ERROR",
        ) from exc
    raise AppException(
        "Agent 1 provider failure",
        status_code=502,
        code="AGENT1_PROVIDER_ERROR",
    ) from exc


def _raise_agent2_http_error(exc: Agent2ProviderError) -> None:
    if isinstance(exc, Agent2ConfigurationError):
        raise AppException(
            "Agent 2 provider configuration error",
            status_code=500,
            code="AGENT2_CONFIGURATION_ERROR",
        ) from exc
    if isinstance(exc, Agent2RateLimitError):
        raise AppException(
            "Agent 2 provider rate limit exceeded",
            status_code=503,
            code="AGENT2_RATE_LIMITED",
        ) from exc
    if isinstance(exc, Agent2TimeoutError):
        raise AppException(
            "Agent 2 provider request timed out",
            status_code=504,
            code="AGENT2_TIMEOUT",
        ) from exc
    if isinstance(exc, Agent2InvalidResponseError):
        raise AppException(
            "Agent 2 returned invalid structured output",
            status_code=502,
            code="AGENT2_INVALID_OUTPUT",
        ) from exc
    if isinstance(exc, Agent2TransientError):
        raise AppException(
            "Agent 2 provider transient failure",
            status_code=502,
            code="AGENT2_TRANSIENT_ERROR",
        ) from exc
    raise AppException(
        "Agent 2 provider failure",
        status_code=502,
        code="AGENT2_PROVIDER_ERROR",
    ) from exc


def _validate_trusted_agent2_context(
    db: Session,
    payload: Agent2Input,
) -> Agent2Input:
    """Verify conversation, message, outbox event, active lease, Agent 1 persistence, and receipt binding."""
    repo = ConversationRepository(db)

    conv = repo.get_conversation(payload.conversation_id)
    if not conv:
        raise NotFoundError("Conversation not found")
    if conv.status in (ConversationStatus.ARCHIVED, ConversationStatus.ESCALATED_TO_TICKET):
        raise ValidationError(f"Cannot run Agent 2 for a {conv.status.value} conversation")

    user_msg = repo.get_message(payload.message_id)
    if not user_msg or user_msg.conversation_id != conv.id:
        raise NotFoundError("AIMessage not found in this conversation")
    if user_msg.sender_type != MessageSenderType.USER:
        raise ValidationError("Agent 2 target message must be a USER message")

    event = db.get(OutboxEvent, payload.event_id)
    if not event:
        raise NotFoundError("OutboxEvent not found")
    if event.aggregate_type != "AI_MESSAGE" or event.aggregate_id != user_msg.id:
        raise ValidationError("OutboxEvent does not match the target AIMessage")

    if not payload.lease_token:
        raise AppException(
            "lease_token is required for Agent 2 execution",
            status_code=409,
            code="MESSAGE_NOT_CLAIMED",
        )

    now = datetime.now(timezone.utc)
    repo.assert_active_lease(
        user_msg,
        event_id=payload.event_id,
        workflow_execution_id=payload.workflow_execution_id,
        lease_token=payload.lease_token,
        now=now,
    )

    agent1_meta = (user_msg.analysis_metadata or {}).get("agent1_result")
    if (
        not isinstance(agent1_meta, dict)
        or agent1_meta.get("event_id") != payload.event_id
        or agent1_meta.get("workflow_execution_id") != payload.workflow_execution_id
    ):
        raise AppException(
            "Agent 1 result has not been persisted for this active lease",
            status_code=409,
            code="AGENT1_RESULT_NOT_PERSISTED",
        )

    if bool(agent1_meta.get("needs_clarification", False)):
        raise AppException(
            "Agent 1 clarification-only turn must bypass Agent 2",
            status_code=409,
            code="AGENT1_CLARIFICATION_REQUIRED",
        )

    # Verify caller-supplied Agent 1 output matches all persisted authoritative fields
    persisted_conf = agent1_meta.get("intent_confidence")
    supplied_conf = payload.agent1_output.intent_confidence
    conf_matches = (
        persisted_conf is None
        or (
            supplied_conf is not None
            and math.isclose(float(supplied_conf), float(persisted_conf), rel_tol=0.0, abs_tol=1e-9)
        )
    )
    if (
        payload.agent1_output.primary_request_type != agent1_meta.get("primary_request_type")
        or payload.agent1_output.intent != agent1_meta.get("intent")
        or not conf_matches
        or bool(payload.agent1_output.multiple_requests_detected)
        != bool(agent1_meta.get("multiple_requests_detected", False))
        or bool(payload.agent1_output.needs_clarification)
        != bool(agent1_meta.get("needs_clarification", False))
    ):
        raise AppException(
            "Supplied Agent 1 output does not match persisted Agent 1 result",
            status_code=422,
            code="AGENT1_OUTPUT_MISMATCH",
        )

    persisted_sensitive = bool(agent1_meta.get("is_sensitive", False))
    effective_sensitive = persisted_sensitive or payload.agent1_output.is_sensitive

    if effective_sensitive:
        if (
            payload.retrieval.outcome != RetrievalOutcome.ZERO_HITS
            or payload.retrieval.hits
            or payload.retrieval.retrieval_receipt is not None
        ):
            raise AppException(
                "Ordinary knowledge retrieval is forbidden for sensitive grievances",
                status_code=422,
                code="SENSITIVE_RETRIEVAL_FORBIDDEN",
            )

    if payload.retrieval.hits and payload.retrieval.retrieval_receipt is None:
        raise AppException(
            "retrieval_receipt is required when retrieval hits are provided",
            status_code=422,
            code="RETRIEVAL_RECEIPT_REQUIRED",
        )

    if payload.retrieval.retrieval_receipt is not None:
        settings = get_settings()
        try:
            receipt = verify_retrieval_receipt(
                payload.retrieval.retrieval_receipt,
                settings.n8n_webhook_secret,
                now=now,
            )
        except ValueError as exc:
            raise AppException(
                "Invalid or expired retrieval receipt",
                status_code=422,
                code="INVALID_RETRIEVAL_RECEIPT",
            ) from exc

        if (
            receipt.get("message_id") != user_msg.id
            or receipt.get("event_id") != payload.event_id
            or (
                receipt.get("conversation_id") is not None
                and receipt.get("conversation_id") != conv.id
            )
        ):
            raise AppException(
                "Retrieval receipt does not match target conversation, message, or event",
                status_code=422,
                code="RETRIEVAL_RECEIPT_MISMATCH",
            )

        receipt_hits = receipt.get("hits")
        if not isinstance(receipt_hits, list) or len(payload.retrieval.hits) != len(receipt_hits):
            raise AppException(
                "Supplied retrieval hits do not match retrieval receipt",
                status_code=422,
                code="RETRIEVAL_HITS_MISMATCH",
            )

        sorted_supplied = sorted(
            payload.retrieval.hits,
            key=lambda h: (h.chunk_id, h.document_id),
        )
        sorted_receipt = sorted(
            receipt_hits,
            key=lambda h: (str(h.get("chunk_id", "")), str(h.get("document_id", ""))),
        )
        for sup_hit, rec_hit in zip(sorted_supplied, sorted_receipt):
            try:
                rec_score = float(rec_hit["similarity_score"])
                rec_version = int(rec_hit["version"])
                rec_chunk_idx = int(rec_hit["chunk_index"])
            except (KeyError, TypeError, ValueError) as exc:
                raise AppException(
                    "Supplied retrieval hits do not match retrieval receipt",
                    status_code=422,
                    code="RETRIEVAL_HITS_MISMATCH",
                ) from exc

            if (
                sup_hit.chunk_id != rec_hit.get("chunk_id")
                or sup_hit.document_id != rec_hit.get("document_id")
                or sup_hit.document_title != rec_hit.get("document_title")
                or sup_hit.source_uri != rec_hit.get("source_uri")
                or sup_hit.version != rec_version
                or sup_hit.chunk_index != rec_chunk_idx
                or not math.isclose(
                    float(sup_hit.similarity_score), rec_score, rel_tol=0.0, abs_tol=1e-9
                )
            ):
                raise AppException(
                    "Supplied retrieval hits do not match retrieval receipt",
                    status_code=422,
                    code="RETRIEVAL_HITS_MISMATCH",
                )

    if effective_sensitive != payload.agent1_output.is_sensitive:
        return payload.model_copy(
            update={
                "agent1_output": payload.agent1_output.model_copy(
                    update={"is_sensitive": effective_sensitive}
                )
            }
        )
    return payload


@router.post(
    "/internal/agents/agent1/analyze",
    response_model=Agent1NormalizedOutput,
    dependencies=[Depends(verify_n8n_request)],
)
def run_agent1_analysis(
    payload: Agent1Input,
    provider: Agent1Provider = Depends(get_agent1_provider),
) -> Agent1NormalizedOutput:
    """Execute Agent 1 NLU classification without mutating business state."""
    try:
        return provider.analyze(payload)
    except Agent1ProviderError as exc:
        logger.warning(
            "internal_agent1.execution_failed message_id=%s error=%s",
            payload.message_id,
            type(exc).__name__,
        )
        _raise_agent1_http_error(exc)
    raise AssertionError("unreachable")


@router.post(
    "/internal/agents/agent2/analyze",
    response_model=Agent2NormalizedOutput,
    dependencies=[Depends(verify_n8n_request)],
)
def run_agent2_analysis(
    payload: Agent2Input,
    db: Session = Depends(get_db),
    provider: Agent2Provider = Depends(get_agent2_provider),
) -> Agent2NormalizedOutput:
    """Verify active lease/Agent 1 state/receipt and execute Agent 2 without mutating DB state."""
    trusted_input = _validate_trusted_agent2_context(db, payload)
    try:
        return provider.analyze(trusted_input)
    except Agent2ProviderError as exc:
        logger.warning(
            "internal_agent2.execution_failed message_id=%s error=%s",
            payload.message_id,
            type(exc).__name__,
        )
        _raise_agent2_http_error(exc)
    raise AssertionError("unreachable")
