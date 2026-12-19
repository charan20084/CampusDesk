from __future__ import annotations

import logging
import math
from typing import Any, Protocol

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.core.config import get_settings

logger = logging.getLogger(__name__)

TASK_RETRIEVAL_DOCUMENT = "RETRIEVAL_DOCUMENT"
TASK_RETRIEVAL_QUERY = "RETRIEVAL_QUERY"


class EmbeddingError(RuntimeError):
    """Raised when embedding generation or validation fails."""


class EmbeddingConfigurationError(EmbeddingError):
    """Raised when embedding provider configuration is missing or invalid."""


class EmbeddingTokenLimitError(EmbeddingError):
    """Raised when input text exceeds the embedding model's token limit."""


class EmbeddingRateLimitError(EmbeddingError):
    """Raised when the upstream embedding provider rate-limits requests."""


class EmbeddingTimeoutError(EmbeddingError):
    """Raised when an embedding request times out."""


class EmbeddingProvider(Protocol):
    """Abstraction for generating document and query embeddings."""

    @property
    def model_name(self) -> str:
        ...

    @property
    def dimensions(self) -> int:
        ...

    def count_tokens(self, text: str) -> int:
        ...

    def embed_document(self, text: str, title: str | None = None) -> list[float]:
        ...

    def embed_documents(self, texts: list[str], title: str | None = None) -> list[list[float]]:
        ...

    def embed_query(self, query: str) -> list[float]:
        ...


def validate_embedding_vector(vector: Any, expected_dimensions: int = 768) -> list[float]:
    """Validate that a vector contains exactly expected_dimensions finite numeric values."""
    if not isinstance(vector, (list, tuple)):
        raise EmbeddingError("Embedding response must be a sequence of numbers")
    if len(vector) != expected_dimensions:
        raise EmbeddingError(
            f"Expected {expected_dimensions}-dimensional embedding, got {len(vector)}"
        )

    validated: list[float] = []
    for idx, val in enumerate(vector):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise EmbeddingError(f"Non-numeric embedding value at index {idx}")
        fval = float(val)
        if not math.isfinite(fval):
            raise EmbeddingError(f"Non-finite embedding value at index {idx}")
        validated.append(fval)
    return validated


class GeminiEmbeddingProvider:
    """Google Gemini embedding provider using the official google-genai SDK."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        max_input_tokens: int | None = None,
        token_safety_margin: int | None = None,
        timeout_seconds: float | None = None,
        client: Any | None = None,
    ) -> None:
        settings = get_settings()
        self._api_key = api_key if api_key is not None else settings.gemini_api_key
        self._model = model or settings.gemini_embedding_model
        self._dimensions = dimensions if dimensions is not None else settings.gemini_embedding_dimensions
        self._max_input_tokens = (
            max_input_tokens if max_input_tokens is not None else settings.gemini_max_input_tokens
        )
        self._token_safety_margin = (
            token_safety_margin
            if token_safety_margin is not None
            else settings.gemini_token_safety_margin
        )
        if self._max_input_tokens < 1 or self._max_input_tokens > 2048:
            raise EmbeddingConfigurationError("max_input_tokens must be between 1 and 2048")
        if self._token_safety_margin < 0 or self._token_safety_margin >= self._max_input_tokens:
            raise EmbeddingConfigurationError(
                "token_safety_margin must be >= 0 and < max_input_tokens"
            )
        self._timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.gemini_timeout_seconds
        )
        self._client = client

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key or not self._api_key.strip():
            raise EmbeddingConfigurationError("GEMINI_API_KEY is not configured")
        timeout_ms = max(int(self._timeout_seconds * 1000), 1000)
        self._client = genai.Client(
            api_key=self._api_key.strip(),
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        return self._client

    def count_tokens(self, text: str) -> int:
        client = self._get_client()
        try:
            resp = client.models.count_tokens(model=self._model, contents=text)
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", None)
            if code == 429:
                logger.warning("gemini.count_tokens_rate_limited model=%s", self._model)
                raise EmbeddingRateLimitError("Gemini token count rate limit exceeded") from exc
            logger.warning("gemini.count_tokens_api_error model=%s status=%s", self._model, code)
            raise EmbeddingError(f"Gemini token count API error (status={code})") from exc
        except TimeoutError as exc:
            logger.warning("gemini.count_tokens_timeout model=%s", self._model)
            raise EmbeddingTimeoutError("Gemini token count request timed out") from exc
        except Exception as exc:
            name = type(exc).__name__
            if "Timeout" in name:
                logger.warning("gemini.count_tokens_timeout model=%s", self._model)
                raise EmbeddingTimeoutError("Gemini token count request timed out") from exc
            logger.warning("gemini.count_tokens_failed model=%s error_type=%s", self._model, name)
            raise EmbeddingError(f"Gemini token count request failed ({name})") from exc

        total = getattr(resp, "total_tokens", None)
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise EmbeddingError("Invalid total_tokens returned by Gemini count_tokens")
        return total

    def embed_document(self, text: str, title: str | None = None) -> list[float]:
        return self.embed_documents([text], title=title)[0]

    def embed_documents(self, texts: list[str], title: str | None = None) -> list[list[float]]:
        if not texts:
            return []

        effective_title = title[:256] if title else None
        title_tokens = self.count_tokens(effective_title) if effective_title else 0
        budget = self._max_input_tokens - self._token_safety_margin

        for idx, t in enumerate(texts):
            if not t or not t.strip():
                raise EmbeddingError(f"Document chunk at index {idx} is empty")
            tokens = self.count_tokens(t)
            total_tokens = tokens + title_tokens
            if total_tokens > budget:
                raise EmbeddingTokenLimitError(
                    f"Chunk at index {idx} exceeds max input tokens "
                    f"({total_tokens} > {budget}, including title={title_tokens} and margin={self._token_safety_margin})"
                )

        return self._embed_batch(
            contents=texts,
            task_type=TASK_RETRIEVAL_DOCUMENT,
            title=effective_title,
        )

    def embed_query(self, query: str) -> list[float]:
        if not query or not query.strip():
            raise EmbeddingError("Search query must not be empty")
        cleaned = query.strip()
        budget = self._max_input_tokens - self._token_safety_margin
        tokens = self.count_tokens(cleaned)
        if tokens > budget:
            raise EmbeddingTokenLimitError(
                f"Search query exceeds max input tokens ({tokens} > {budget}, margin={self._token_safety_margin})"
            )
        return self._embed_batch(
            contents=[cleaned],
            task_type=TASK_RETRIEVAL_QUERY,
            title=None,
        )[0]

    def _embed_batch(
        self,
        contents: list[str],
        task_type: str,
        title: str | None,
    ) -> list[list[float]]:
        client = self._get_client()
        config_kwargs: dict[str, Any] = {
            "task_type": task_type,
            "output_dimensionality": self._dimensions,
        }
        if title and task_type == TASK_RETRIEVAL_DOCUMENT:
            config_kwargs["title"] = title[:256]

        config = types.EmbedContentConfig(**config_kwargs)

        try:
            response = client.models.embed_content(
                model=self._model,
                contents=contents,
                config=config,
            )
        except genai_errors.APIError as exc:
            code = getattr(exc, "code", None)
            if code == 429:
                logger.warning("gemini.embedding_rate_limited model=%s", self._model)
                raise EmbeddingRateLimitError("Gemini embedding rate limit exceeded") from exc
            logger.warning("gemini.embedding_api_error model=%s status=%s", self._model, code)
            raise EmbeddingError(f"Gemini embedding API error (status={code})") from exc
        except TimeoutError as exc:
            logger.warning("gemini.embedding_timeout model=%s", self._model)
            raise EmbeddingTimeoutError("Gemini embedding request timed out") from exc
        except Exception as exc:
            name = type(exc).__name__
            if "Timeout" in name:
                logger.warning("gemini.embedding_timeout model=%s", self._model)
                raise EmbeddingTimeoutError("Gemini embedding request timed out") from exc
            logger.warning("gemini.embedding_failed model=%s error_type=%s", self._model, name)
            raise EmbeddingError(f"Gemini embedding request failed ({name})") from exc

        embeddings = getattr(response, "embeddings", None)
        if not embeddings or len(embeddings) != len(contents):
            raise EmbeddingError(
                f"Expected {len(contents)} embeddings from Gemini, got {len(embeddings or [])}"
            )

        results: list[list[float]] = []
        for item in embeddings:
            values = getattr(item, "values", None)
            results.append(validate_embedding_vector(values, expected_dimensions=self._dimensions))
        return results
