from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Callable, Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.agents.agent1.prompt import (
    AGENT1_PROMPT_VERSION,
    AGENT1_SYSTEM_PROMPT,
    build_agent1_user_payload,
)
from app.agents.agent1.schemas import Agent1Input, Agent1NormalizedOutput
from app.agents.agent1.validator import (
    Agent1OutputValidationError,
    normalize_and_validate_agent1_output,
)
from app.core.config import get_settings

logger = logging.getLogger(__name__)

_JSON_OUTPUT_CONTRACT_HINT = """
Return ONLY a single JSON object with these exact keys:
{
  "primary_request_type": "INFORMATIONAL_QUERY | SERVICE_REQUEST | COMPLAINT | SENSITIVE_GRIEVANCE | UNCLEAR",
  "intent": "string or null (<= 100 chars)",
  "intent_confidence": "number in [0.0, 1.0] or null",
  "extracted_fields": [{"key": "string", "value": "string | number | boolean | string[] | null"}],
  "multiple_requests_detected": "boolean",
  "needs_clarification": "boolean",
  "clarification_questions": "string[] or null (1-5 items if needs_clarification=true)",
  "missing_information": "string[] or null",
  "is_sensitive": "boolean",
  "recommended_category_code": "string or null",
  "recommended_department_code": "string or null"
}
""".strip()


class Agent1ProviderError(RuntimeError):
    """Base error for Agent 1 generative provider failures."""


class Agent1ConfigurationError(Agent1ProviderError):
    """Raised when Gemini API credentials, configuration, or auth fail permanently."""


class Agent1RateLimitError(Agent1ProviderError):
    """Raised when Gemini API rate-limits requests (HTTP 429)."""


class Agent1TransientError(Agent1ProviderError):
    """Raised on transient upstream server or network errors."""


class Agent1TimeoutError(Agent1ProviderError):
    """Raised when a Gemini Agent 1 request times out."""


class Agent1InvalidResponseError(Agent1ProviderError):
    """Raised when Gemini returns empty, non-JSON, or schema/taxonomy-invalid output."""


@dataclass(frozen=True)
class Agent1CallStats:
    model: str
    prompt_version: str
    latency_ms: float
    retries: int


class Agent1Provider(Protocol):
    """Protocol for Agent 1 NLU providers."""

    @property
    def model_name(self) -> str:
        ...

    @property
    def prompt_version(self) -> str:
        ...

    def analyze(self, agent1_input: Agent1Input) -> Agent1NormalizedOutput:
        ...


class GeminiAgent1Provider:
    """Gemini generative provider for CampusDesk Agent 1 using google-genai."""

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
        self._model = (model or settings.gemini_agent1_model).strip()
        if not self._model:
            raise Agent1ConfigurationError("Agent 1 model identifier must not be empty")
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.gemini_agent1_timeout_seconds
        )
        if self._timeout_seconds < 1.0 or self._timeout_seconds > 120.0:
            raise Agent1ConfigurationError("Agent 1 timeout_seconds must be between 1.0 and 120.0")
        self._max_retries = (
            max_retries if max_retries is not None else settings.gemini_agent1_max_retries
        )
        if self._max_retries < 0 or self._max_retries > 5:
            raise Agent1ConfigurationError("Agent 1 max_retries must be between 0 and 5")
        self._temperature = (
            temperature if temperature is not None else settings.gemini_agent1_temperature
        )
        self._client = client
        self._sleep = sleep_fn

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def prompt_version(self) -> str:
        return AGENT1_PROMPT_VERSION

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key or not self._api_key.strip():
            raise Agent1ConfigurationError("GEMINI_API_KEY is not configured")
        timeout_ms = max(int(self._timeout_seconds * 1000), 1000)
        self._client = genai.Client(
            api_key=self._api_key.strip(),
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        return self._client

    def analyze(self, agent1_input: Agent1Input) -> Agent1NormalizedOutput:
        output, _ = self.analyze_with_stats(agent1_input)
        return output

    def analyze_with_stats(
        self, agent1_input: Agent1Input
    ) -> tuple[Agent1NormalizedOutput, Agent1CallStats]:
        client = self._get_client()
        system_instruction = f"{AGENT1_SYSTEM_PROMPT}\n\n{_JSON_OUTPUT_CONTRACT_HINT}"
        user_payload = build_agent1_user_payload(agent1_input)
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
                    logger.error("agent1.gemini_auth_failed model=%s status=%s", self._model, code)
                    raise Agent1ConfigurationError(
                        f"Gemini authentication failed (status={code})"
                    ) from exc
                if code == 400 or code == 404:
                    logger.error("agent1.gemini_request_rejected model=%s status=%s", self._model, code)
                    raise Agent1ConfigurationError(
                        f"Gemini request/model invalid (status={code})"
                    ) from exc
                if code == 429:
                    err: Agent1ProviderError = Agent1RateLimitError(
                        "Gemini Agent 1 rate limit exceeded"
                    )
                elif code is not None and code >= 500:
                    err = Agent1TransientError(f"Gemini server error (status={code})")
                else:
                    err = Agent1TransientError(f"Gemini API error (status={code})")

                if retries >= self._max_retries:
                    logger.warning(
                        "agent1.gemini_retries_exhausted model=%s status=%s retries=%s",
                        self._model,
                        code,
                        retries,
                    )
                    raise err from exc
                retries += 1
                self._sleep(0.5 * (2 ** (retries - 1)))
            except TimeoutError as exc:
                if retries >= self._max_retries:
                    logger.warning("agent1.gemini_timeout model=%s retries=%s", self._model, retries)
                    raise Agent1TimeoutError("Gemini Agent 1 request timed out") from exc
                retries += 1
                self._sleep(0.5 * (2 ** (retries - 1)))
            except Exception as exc:
                name = type(exc).__name__
                if "Timeout" in name:
                    if retries >= self._max_retries:
                        raise Agent1TimeoutError("Gemini Agent 1 request timed out") from exc
                    retries += 1
                    self._sleep(0.5 * (2 ** (retries - 1)))
                else:
                    if retries >= self._max_retries:
                        logger.warning(
                            "agent1.gemini_unexpected_error model=%s error_type=%s",
                            self._model,
                            name,
                        )
                        raise Agent1TransientError(f"Gemini request failed ({name})") from exc
                    retries += 1
                    self._sleep(0.5 * (2 ** (retries - 1)))

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        raw_text = getattr(response, "text", None)
        if not isinstance(raw_text, str) or not raw_text.strip():
            logger.warning("agent1.gemini_empty_response model=%s", self._model)
            raise Agent1InvalidResponseError("Gemini returned an empty response")

        try:
            normalized = normalize_and_validate_agent1_output(raw_text, agent1_input.taxonomy)
        except Agent1OutputValidationError as exc:
            logger.warning(
                "agent1.gemini_invalid_output model=%s message_id=%s error=%s",
                self._model,
                agent1_input.message_id,
                type(exc).__name__,
            )
            raise Agent1InvalidResponseError(f"Agent 1 output validation failed: {exc}") from exc

        logger.info(
            "agent1.gemini_evaluated model=%s prompt_version=%s message_id=%s "
            "primary_request_type=%s latency_ms=%.1f retries=%s",
            self._model,
            AGENT1_PROMPT_VERSION,
            agent1_input.message_id,
            normalized.primary_request_type,
            elapsed_ms,
            retries,
        )
        return normalized, Agent1CallStats(
            model=self._model,
            prompt_version=AGENT1_PROMPT_VERSION,
            latency_ms=elapsed_ms,
            retries=retries,
        )
