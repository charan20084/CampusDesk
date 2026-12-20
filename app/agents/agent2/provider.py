from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Callable, Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.agents.agent2.prompt import (
    AGENT2_PROMPT_VERSION,
    AGENT2_SYSTEM_PROMPT,
    build_agent2_user_payload,
)
from app.agents.agent2.schemas import (
    Agent2AnswerStatus,
    Agent2Input,
    Agent2NormalizedOutput,
    EvidenceSufficiency,
    RetrievalOutcome,
)
from app.agents.agent2.validator import (
    Agent2OutputValidationError,
    normalize_and_validate_agent2_output,
)
from app.core.config import get_settings
from app.modules.ai_conversations.models import ProcessingStatus
from app.modules.ai_conversations.schemas import AICallbackRequest

logger = logging.getLogger(__name__)

_JSON_OUTPUT_CONTRACT_HINT = """
Return ONLY a single JSON object with these exact keys:
{
  "answer_status": "ANSWERABLE | PARTIALLY_ANSWERABLE | INSUFFICIENT_EVIDENCE | NO_KNOWLEDGE_FOUND | CONFLICTING_EVIDENCE | OUT_OF_SCOPE | CLARIFICATION_REQUIRED | HUMAN_ESCALATION | CONFIDENTIAL_ROUTE_REQUIRED | RETRIEVAL_FAILED",
  "can_answer": "boolean",
  "evidence_sufficiency": "SUFFICIENT | PARTIAL | INSUFFICIENT | NONE | CONFLICTING | NOT_APPLICABLE",
  "evidence_confidence": "number in [0.0, 1.0] or null",
  "evidence_conflict_detected": "boolean",
  "assistant_reply": "string or null",
  "needs_clarification": "boolean",
  "clarification_questions": "string[] or null (1-5 items if needs_clarification=true)",
  "missing_information": "string[] or null (<= 10 items)",
  "requires_human_intervention": "boolean",
  "is_sensitive": "boolean",
  "recommended_category_code": "string or null",
  "recommended_department_code": "string or null",
  "proposed_title": "string or null (<= 200 chars)",
  "proposed_description": "string or null",
  "proposed_priority": "LOW | MEDIUM | HIGH | URGENT | null",
  "citations": [{"chunk_id": "string", "excerpt": "string or null"}],
  "conflicting_document_ids": "string[] or null"
}
""".strip()


class Agent2ProviderError(RuntimeError):
    """Base error for Agent 2 generative provider failures."""


class Agent2ConfigurationError(Agent2ProviderError):
    """Raised when Gemini API credentials, configuration, or auth fail permanently."""


class Agent2RateLimitError(Agent2ProviderError):
    """Raised when Gemini API rate-limits requests (HTTP 429)."""


class Agent2TransientError(Agent2ProviderError):
    """Raised on transient upstream server or network errors."""


class Agent2TimeoutError(Agent2ProviderError):
    """Raised when a Gemini Agent 2 request times out."""


class Agent2InvalidResponseError(Agent2ProviderError):
    """Raised when Gemini returns empty, non-JSON, or schema/provenance/invariant-invalid output."""


@dataclass(frozen=True)
class Agent2CallStats:
    model: str
    prompt_version: str
    latency_ms: float
    retries: int
    short_circuited: bool = False


class Agent2Provider(Protocol):
    """Protocol for Agent 2 Knowledge & Context Analysis providers."""

    @property
    def model_name(self) -> str:
        ...

    @property
    def prompt_version(self) -> str:
        ...

    def analyze(self, agent2_input: Agent2Input) -> Agent2NormalizedOutput:
        ...


def provider_error_to_failed_callback(
    agent2_input: Agent2Input,
    exc: Agent2ProviderError,
) -> AICallbackRequest:
    """Map a controlled Agent2ProviderError to a sanitized FAILED AICallbackRequest."""
    error_code = type(exc).__name__
    return AICallbackRequest(
        message_id=agent2_input.message_id,
        event_id=agent2_input.event_id,
        workflow_execution_id=agent2_input.workflow_execution_id,
        lease_token=agent2_input.lease_token,
        processing_status=ProcessingStatus.FAILED,
        error_message=f"Agent 2 provider failure ({error_code})",
    )


class GeminiAgent2Provider:
    """Gemini generative provider for CampusDesk Agent 2 using google-genai."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        temperature: float | None = None,
        client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.gemini_api_key
        self._model = (model or settings.gemini_agent2_model).strip()
        if not self._model:
            raise Agent2ConfigurationError("Agent 2 model identifier must not be empty")
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.gemini_agent2_timeout_seconds
        )
        if self._timeout_seconds < 1.0 or self._timeout_seconds > 120.0:
            raise Agent2ConfigurationError("Agent 2 timeout_seconds must be between 1.0 and 120.0")
        self._max_retries = (
            max_retries if max_retries is not None else settings.gemini_agent2_max_retries
        )
        if self._max_retries < 0 or self._max_retries > 5:
            raise Agent2ConfigurationError("Agent 2 max_retries must be between 0 and 5")
        self._temperature = (
            temperature if temperature is not None else settings.gemini_agent2_temperature
        )
        self._client = client
        self._sleep = sleep_fn

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def prompt_version(self) -> str:
        return AGENT2_PROMPT_VERSION

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key or not self._api_key.strip():
            raise Agent2ConfigurationError("GEMINI_API_KEY is not configured")
        timeout_ms = max(int(self._timeout_seconds * 1000), 1000)
        self._client = genai.Client(
            api_key=self._api_key.strip(),
            http_options=types.HttpOptions(
                timeout=timeout_ms,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        return self._client

    def analyze(self, agent2_input: Agent2Input) -> Agent2NormalizedOutput:
        output, _ = self.analyze_with_stats(agent2_input)
        return output

    def analyze_with_stats(
        self, agent2_input: Agent2Input
    ) -> tuple[Agent2NormalizedOutput, Agent2CallStats]:
        if agent2_input.retrieval.outcome == RetrievalOutcome.INFRASTRUCTURE_FAILURE:
            normalized = Agent2NormalizedOutput(
                answer_status=Agent2AnswerStatus.RETRIEVAL_FAILED,
                can_answer=False,
                evidence_sufficiency=EvidenceSufficiency.NONE,
                is_sensitive=agent2_input.agent1_output.is_sensitive,
            )
            return normalized, Agent2CallStats(
                model=self._model,
                prompt_version=AGENT2_PROMPT_VERSION,
                latency_ms=0.0,
                retries=0,
                short_circuited=True,
            )

        client = self._get_client()
        system_instruction = f"{AGENT2_SYSTEM_PROMPT}\n\n{_JSON_OUTPUT_CONTRACT_HINT}"
        user_payload = build_agent2_user_payload(agent2_input)
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=self._temperature,
            response_mime_type="application/json",
        )

        started = time.perf_counter()
        retries = 0
        while True:
            try:
                response = client.models.generate_content(
                    model=self._model,
                    contents=user_payload,
                    config=config,
                )
                break
            except genai_errors.APIError as exc:
                code = getattr(exc, "code", None)
                if code in (401, 403):
                    logger.error("agent2.gemini_auth_failed model=%s status=%s", self._model, code)
                    raise Agent2ConfigurationError(
                        f"Gemini authentication failed (status={code})"
                    ) from exc
                if code in (400, 404, 422):
                    logger.error("agent2.gemini_request_rejected model=%s status=%s", self._model, code)
                    raise Agent2ConfigurationError(
                        f"Gemini request/model invalid (status={code})"
                    ) from exc
                if code == 429:
                    err: Agent2ProviderError = Agent2RateLimitError(
                        "Gemini Agent 2 rate limit exceeded"
                    )
                elif code is not None and code >= 500:
                    err = Agent2TransientError(f"Gemini server error (status={code})")
                else:
                    err = Agent2TransientError(f"Gemini API error (status={code})")

                if retries >= self._max_retries:
                    logger.warning(
                        "agent2.gemini_retries_exhausted model=%s status=%s retries=%s",
                        self._model,
                        code,
                        retries,
                    )
                    raise err from exc
                retries += 1
                self._sleep(min(0.5 * (2 ** (retries - 1)), 8.0))
            except TimeoutError as exc:
                if retries >= self._max_retries:
                    logger.warning("agent2.gemini_timeout model=%s retries=%s", self._model, retries)
                    raise Agent2TimeoutError("Gemini Agent 2 request timed out") from exc
                retries += 1
                self._sleep(min(0.5 * (2 ** (retries - 1)), 8.0))
            except Exception as exc:
                name = type(exc).__name__
                if "Timeout" in name:
                    if retries >= self._max_retries:
                        raise Agent2TimeoutError("Gemini Agent 2 request timed out") from exc
                    retries += 1
                    self._sleep(min(0.5 * (2 ** (retries - 1)), 8.0))
                else:
                    if retries >= self._max_retries:
                        logger.warning(
                            "agent2.gemini_unexpected_error model=%s error_type=%s",
                            self._model,
                            name,
                        )
                        raise Agent2TransientError(f"Gemini request failed ({name})") from exc
                    retries += 1
                    self._sleep(min(0.5 * (2 ** (retries - 1)), 8.0))

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        raw_text = getattr(response, "text", None)
        if not isinstance(raw_text, str) or not raw_text.strip():
            logger.warning("agent2.gemini_empty_response model=%s", self._model)
            raise Agent2InvalidResponseError("Gemini returned an empty response")

        try:
            normalized = normalize_and_validate_agent2_output(raw_text, agent2_input)
        except Agent2OutputValidationError as exc:
            logger.warning(
                "agent2.gemini_invalid_output model=%s message_id=%s error=%s",
                self._model,
                agent2_input.message_id,
                type(exc).__name__,
            )
            raise Agent2InvalidResponseError(f"Agent 2 output validation failed: {exc}") from exc

        logger.info(
            "agent2.gemini_evaluated model=%s prompt_version=%s message_id=%s "
            "answer_status=%s latency_ms=%.1f retries=%s",
            self._model,
            AGENT2_PROMPT_VERSION,
            agent2_input.message_id,
            normalized.answer_status.value,
            elapsed_ms,
            retries,
        )
        return normalized, Agent2CallStats(
            model=self._model,
            prompt_version=AGENT2_PROMPT_VERSION,
            latency_ms=elapsed_ms,
            retries=retries,
        )
