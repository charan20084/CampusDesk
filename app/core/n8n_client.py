from __future__ import annotations

import json
import logging
import time
from typing import Any, Protocol

import httpx

from app.core.config import get_settings
from app.core.security import sign_n8n_payload

logger = logging.getLogger(__name__)


class WorkflowDispatcher(Protocol):
    """Port for dispatching asynchronous workflows to n8n."""

    def dispatch(self, path: str, payload: dict[str, Any]) -> bool:
        """Send an event payload to an n8n webhook path. Returns True if accepted."""
        ...


class N8nWebhookDispatcher:
    """HTTP webhook client for n8n workflow orchestration."""

    def __init__(self) -> None:
        settings = get_settings()
        self._base_url = settings.n8n_webhook_base_url.rstrip("/")
        self._secret = settings.n8n_webhook_secret
        self._timeout = settings.n8n_timeout_seconds

    def dispatch(self, path: str, payload: dict[str, Any]) -> bool:
        url = f"{self._base_url}/{path.lstrip('/')}"
        raw_body = json.dumps(payload, default=str).encode("utf-8")
        timestamp = str(int(time.time()))
        signature = sign_n8n_payload(raw_body, self._secret, timestamp=timestamp)
        headers = {
            "Content-Type": "application/json",
            "X-CampusDesk-Timestamp": timestamp,
            "X-CampusDesk-Signature": signature,
        }
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, content=raw_body, headers=headers)
                response.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("n8n webhook dispatch failed for %s: %s", url, exc)
            return False
