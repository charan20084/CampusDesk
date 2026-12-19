from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.core.config import get_settings
from app.core.security import sign_n8n_payload

logger = logging.getLogger(__name__)

_PERMANENT_HTTP_STATUSES = {400, 401, 403, 404, 422}


@dataclass(frozen=True)
class DispatchResult:
    ok: bool
    status_code: int | None
    is_permanent: bool
    error_message: str | None = None


class WorkflowDispatcher(Protocol):
    """Port for dispatching asynchronous workflows to n8n."""

    def dispatch(self, path: str, payload: dict[str, Any]) -> bool:
        """Send an event payload to an n8n webhook path. Returns True if accepted."""
        ...

    def dispatch_with_result(self, path: str, payload: dict[str, Any]) -> DispatchResult:
        """Send an event payload and return structured delivery status."""
        ...


class N8nWebhookDispatcher:
    """HTTP webhook client for n8n workflow orchestration."""

    def __init__(self) -> None:
        settings = get_settings()
        self._base_url = settings.n8n_webhook_base_url.rstrip("/")
        self._secret = settings.n8n_webhook_secret
        self._timeout = settings.n8n_timeout_seconds

    def dispatch(self, path: str, payload: dict[str, Any]) -> bool:
        return self.dispatch_with_result(path, payload).ok

    def dispatch_with_result(self, path: str, payload: dict[str, Any]) -> DispatchResult:
        url = f"{self._base_url}/{path.lstrip('/')}"
        raw_body = json.dumps(payload, default=str).encode("utf-8")
        timestamp = str(int(time.time()))
        signature = sign_n8n_payload(raw_body, self._secret, timestamp=timestamp)
        headers = {
            "Content-Type": "application/json",
            "X-CampusDesk-Timestamp": timestamp,
            "X-CampusDesk-Signature": signature,
        }
        idempotency_key = payload.get("idempotency_key") or payload.get("event_id")
        if idempotency_key:
            headers["X-Idempotency-Key"] = str(idempotency_key)

        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, content=raw_body, headers=headers)
            if 200 <= response.status_code < 300:
                return DispatchResult(ok=True, status_code=response.status_code, is_permanent=False)

            is_perm = response.status_code in _PERMANENT_HTTP_STATUSES
            err = f"HTTP {response.status_code} from n8n webhook '{path}'"
            logger.warning("n8n webhook non-2xx for %s: %s", path, err)
            return DispatchResult(
                ok=False,
                status_code=response.status_code,
                is_permanent=is_perm,
                error_message=err,
            )
        except httpx.TimeoutException:
            err = f"Timeout calling n8n webhook '{path}'"
            logger.warning(err)
            return DispatchResult(ok=False, status_code=None, is_permanent=False, error_message=err)
        except httpx.RequestError as exc:
            err = f"Network error calling n8n webhook '{path}': {type(exc).__name__}"
            logger.warning(err)
            return DispatchResult(ok=False, status_code=None, is_permanent=False, error_message=err)
        except Exception as exc:
            err = f"Unexpected error calling n8n webhook '{path}': {type(exc).__name__}"
            logger.warning(err)
            return DispatchResult(ok=False, status_code=None, is_permanent=False, error_message=err)
