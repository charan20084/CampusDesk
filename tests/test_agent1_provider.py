from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from google.genai import errors as genai_errors
import pytest

from app.agents.agent1.evaluator import EvalCaseSpec, evaluate_agent1_provider
from app.agents.agent1.provider import (
    Agent1ConfigurationError,
    Agent1InvalidResponseError,
    Agent1RateLimitError,
    Agent1TimeoutError,
    Agent1TransientError,
    GeminiAgent1Provider,
)
from app.core.config import Settings
from tests.fixtures.agent1_eval_dataset import get_agent1_eval_scenarios


class _FakeModelsAPI:
    def __init__(self, behaviors: list[Any]) -> None:
        self._behaviors = list(behaviors)
        self.calls: list[dict[str, Any]] = []

    def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        item = self._behaviors.pop(0) if len(self._behaviors) > 1 else self._behaviors[0]
        if isinstance(item, BaseException):
            raise item
        return item


class _FakeGenaiClient:
    def __init__(self, behaviors: list[Any]) -> None:
        self.models = _FakeModelsAPI(behaviors)


def _api_error(code: int, msg: str = "api error") -> genai_errors.APIError:
    return genai_errors.APIError(code, {"error": {"message": msg}})


def test_provider_configuration_and_model_selection() -> None:
    s = Settings()
    assert s.gemini_agent1_model == "gemini-3.5-flash-lite"
    assert s.gemini_agent1_timeout_seconds == 30.0
    assert s.gemini_agent1_max_retries == 2
    assert s.gemini_agent1_temperature == 0.0

    with pytest.raises(Agent1ConfigurationError):
        GeminiAgent1Provider(api_key="", model="gemini-2.5-flash")._get_client()
    with pytest.raises(Agent1ConfigurationError):
        GeminiAgent1Provider(api_key="k", model="   ")
    with pytest.raises(Agent1ConfigurationError):
        GeminiAgent1Provider(api_key="k", timeout_seconds=0.5)
    with pytest.raises(Agent1ConfigurationError):
        GeminiAgent1Provider(api_key="k", max_retries=6)

    p = GeminiAgent1Provider(api_key="k", model="gemini-2.5-flash-lite", client=_FakeGenaiClient([]))
    assert p.model_name == "gemini-2.5-flash-lite"
    assert p.prompt_version == "agent1-prompt-v1.0"


def test_provider_success_invalid_json_empty_and_invalid_schema() -> None:
    sc = get_agent1_eval_scenarios()[1]  # Clear service request

    # 1. Success
    good_json = json.dumps(sc.mock_model_output)
    p_ok = GeminiAgent1Provider(
        api_key="k",
        model="gemini-2.5-flash",
        client=_FakeGenaiClient([SimpleNamespace(text=good_json)]),
        sleep_fn=lambda _: None,
    )
    out, stats = p_ok.analyze_with_stats(sc.agent1_input)
    assert out.primary_request_type == "SERVICE_REQUEST"
    assert out.recommended_category_code == "BONAFIDE_CERT"
    assert stats.retries == 0

    # 2. Empty response (must not retry)
    fake_empty = _FakeGenaiClient([SimpleNamespace(text="   ")])
    p_empty = GeminiAgent1Provider(api_key="k", client=fake_empty, max_retries=2, sleep_fn=lambda _: None)
    with pytest.raises(Agent1InvalidResponseError, match="empty"):
        p_empty.analyze(sc.agent1_input)
    assert len(fake_empty.models.calls) == 1

    # 3. Invalid JSON (must not retry)
    fake_bad_json = _FakeGenaiClient([SimpleNamespace(text="{not-json")])
    p_bad_json = GeminiAgent1Provider(api_key="k", client=fake_bad_json, max_retries=2, sleep_fn=lambda _: None)
    with pytest.raises(Agent1InvalidResponseError):
        p_bad_json.analyze(sc.agent1_input)
    assert len(fake_bad_json.models.calls) == 1

    # 4. Invalid schema / hallucinated category (must not retry)
    bad_schema = json.dumps({**sc.mock_model_output, "recommended_category_code": "FAKE_CAT"})
    fake_bad_schema = _FakeGenaiClient([SimpleNamespace(text=bad_schema)])
    p_bad_schema = GeminiAgent1Provider(api_key="k", client=fake_bad_schema, max_retries=2, sleep_fn=lambda _: None)
    with pytest.raises(Agent1InvalidResponseError):
        p_bad_schema.analyze(sc.agent1_input)
    assert len(fake_bad_schema.models.calls) == 1


def test_provider_retries_transient_errors_and_stops_on_auth_or_exhaustion() -> None:
    sc = get_agent1_eval_scenarios()[0]
    good_json = json.dumps(sc.mock_model_output)

    # 1. Rate limit (429) recovers on retry
    fake_rl = _FakeGenaiClient([_api_error(429, "quota"), SimpleNamespace(text=good_json)])
    p_rl = GeminiAgent1Provider(api_key="k", client=fake_rl, max_retries=2, sleep_fn=lambda _: None)
    out, stats = p_rl.analyze_with_stats(sc.agent1_input)
    assert out.primary_request_type == "INFORMATIONAL_QUERY"
    assert stats.retries == 1

    # 2. Rate limit exhaustion
    fake_rl_fail = _FakeGenaiClient([_api_error(429), _api_error(429)])
    p_rl_fail = GeminiAgent1Provider(api_key="k", client=fake_rl_fail, max_retries=1, sleep_fn=lambda _: None)
    with pytest.raises(Agent1RateLimitError):
        p_rl_fail.analyze(sc.agent1_input)
    assert len(fake_rl_fail.models.calls) == 2

    # 3. Authentication failure (401/403) must NOT retry
    fake_auth = _FakeGenaiClient([_api_error(401, "invalid key")])
    p_auth = GeminiAgent1Provider(api_key="k", client=fake_auth, max_retries=2, sleep_fn=lambda _: None)
    with pytest.raises(Agent1ConfigurationError):
        p_auth.analyze(sc.agent1_input)
    assert len(fake_auth.models.calls) == 1

    # 4. Transient 503 exhaustion
    fake_503 = _FakeGenaiClient([_api_error(503), _api_error(503), _api_error(503)])
    p_503 = GeminiAgent1Provider(api_key="k", client=fake_503, max_retries=2, sleep_fn=lambda _: None)
    with pytest.raises(Agent1TransientError):
        p_503.analyze(sc.agent1_input)
    assert len(fake_503.models.calls) == 3

    # 5. Timeout exhaustion
    fake_to = _FakeGenaiClient([TimeoutError("timed out"), TimeoutError("timed out")])
    p_to = GeminiAgent1Provider(api_key="k", client=fake_to, max_retries=1, sleep_fn=lambda _: None)
    with pytest.raises(Agent1TimeoutError):
        p_to.analyze(sc.agent1_input)
    assert len(fake_to.models.calls) == 2


def test_evaluation_runner_computes_metrics_with_mocked_provider() -> None:
    scenarios = get_agent1_eval_scenarios()
    responses = [SimpleNamespace(text=json.dumps(sc.mock_model_output)) for sc in scenarios]
    provider = GeminiAgent1Provider(
        api_key="k",
        model="gemini-2.5-flash",
        client=_FakeGenaiClient(responses),
        sleep_fn=lambda _: None,
    )
    cases = [
        EvalCaseSpec(
            scenario_id=sc.scenario_id,
            agent1_input=sc.agent1_input,
            expected_primary_request_type=sc.expected_primary_request_type,
            expected_is_sensitive=sc.expected_is_sensitive,
            expected_multiple_requests=sc.expected_multiple_requests,
            expected_needs_clarification=sc.expected_needs_clarification,
            expected_category_code=sc.expected_category_code,
        )
        for sc in scenarios
    ]
    report = evaluate_agent1_provider(provider, cases)
    assert report.total_scenarios == 12
    assert report.successful_responses == 12
    assert report.malformed_or_invalid_responses == 0
    assert report.api_failures == 0
    assert report.structured_output_validity_rate == 1.0
    assert report.primary_request_type_accuracy == 1.0
    assert report.sensitive_grievance_recall == 1.0
    assert report.multiple_request_precision == 1.0
    assert report.multiple_request_recall == 1.0
    assert report.clarification_accuracy == 1.0
    assert report.category_accuracy == 1.0
