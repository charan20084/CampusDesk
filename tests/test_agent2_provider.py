from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from google.genai import errors as genai_errors
import pytest

from app.agents.agent2.evaluator import evaluate_agent2_provider
from app.agents.agent2.provider import (
    Agent2ConfigurationError,
    Agent2InvalidResponseError,
    Agent2RateLimitError,
    Agent2TimeoutError,
    Agent2TransientError,
    GeminiAgent2Provider,
    provider_error_to_failed_callback,
)
from app.agents.agent2.schemas import Agent2AnswerStatus
from app.core.config import Settings
from app.modules.ai_conversations.models import ProcessingStatus
from tests.fixtures.agent2_eval_dataset import get_agent2_eval_cases_and_mock_responses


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


def _case_by_id(scenario_id: str):
    cases, mocks = get_agent2_eval_cases_and_mock_responses()
    for c in cases:
        if c.scenario_id == scenario_id:
            return c, mocks[scenario_id]
    raise KeyError(scenario_id)


def test_agent2_provider_configuration_and_defaults() -> None:
    s = Settings()
    assert s.gemini_agent2_model == "gemini-3.5-flash-lite"
    assert s.gemini_agent2_timeout_seconds == 30.0
    assert s.gemini_agent2_max_retries == 2
    assert s.gemini_agent2_temperature == 0.0

    with pytest.raises(Agent2ConfigurationError):
        GeminiAgent2Provider(api_key="", model="gemini-3.5-flash-lite")._get_client()
    with pytest.raises(Agent2ConfigurationError):
        GeminiAgent2Provider(api_key="k", model="  ")
    with pytest.raises(Agent2ConfigurationError):
        GeminiAgent2Provider(api_key="k", timeout_seconds=0.5)
    with pytest.raises(Agent2ConfigurationError):
        GeminiAgent2Provider(api_key="k", max_retries=6)

    p = GeminiAgent2Provider(api_key="k", model="gemini-3.5-flash-lite", client=_FakeGenaiClient([]))
    assert p.model_name == "gemini-3.5-flash-lite"
    assert p.prompt_version == "agent2-prompt-v1.1"


def test_agent2_provider_valid_response_redacts_tokens_and_preserves_callback_receipt() -> None:
    case, raw_json = _case_by_id("01_fully_answerable")
    inp = case.agent2_input.model_copy(
        update={
            "lease_token": "SECRET-LEASE-XYZ",
            "event_id": "SECRET-EVENT-123",
            "workflow_execution_id": "SECRET-EXEC-456",
            "retrieval": case.agent2_input.retrieval.model_copy(
                update={"retrieval_receipt": "SIGNED-RECEIPT-DATA.HMAC-SIG"}
            ),
        }
    )

    fake_client = _FakeGenaiClient([SimpleNamespace(text=raw_json)])
    provider = GeminiAgent2Provider(
        api_key="SECRET-GEMINI-KEY-999",
        client=fake_client,
        sleep_fn=lambda _: None,
    )
    out, stats = provider.analyze_with_stats(inp)
    assert out.answer_status == Agent2AnswerStatus.ANSWERABLE
    assert out.can_answer is True
    assert stats.retries == 0

    # Verify security tokens & API key never entered the Gemini request
    assert len(fake_client.models.calls) == 1
    sent_contents = fake_client.models.calls[0]["contents"]
    assert "SECRET-LEASE-XYZ" not in sent_contents
    assert "SIGNED-RECEIPT-DATA.HMAC-SIG" not in sent_contents
    assert "SECRET-EVENT-123" not in sent_contents
    assert "SECRET-EXEC-456" not in sent_contents
    assert "SECRET-GEMINI-KEY-999" not in sent_contents

    # Verify trusted fields remain available for callback mapping
    cb = out.to_callback_request(inp)
    assert cb.processing_status == ProcessingStatus.COMPLETED
    assert cb.lease_token == "SECRET-LEASE-XYZ"
    assert cb.event_id == "SECRET-EVENT-123"
    assert cb.workflow_execution_id == "SECRET-EXEC-456"
    assert cb.retrieval_receipt == "SIGNED-RECEIPT-DATA.HMAC-SIG"


def test_agent2_provider_rejects_empty_malformed_missing_fields_and_invariant_violations() -> None:
    case, _ = _case_by_id("01_fully_answerable")
    inp = case.agent2_input

    # 1. Empty response (no retry)
    c_empty = _FakeGenaiClient([SimpleNamespace(text="   ")])
    with pytest.raises(Agent2InvalidResponseError, match="empty"):
        GeminiAgent2Provider(api_key="k", client=c_empty, max_retries=2, sleep_fn=lambda _: None).analyze(inp)
    assert len(c_empty.models.calls) == 1

    # 2. Malformed JSON (no retry)
    c_bad = _FakeGenaiClient([SimpleNamespace(text="{not-valid-json")])
    with pytest.raises(Agent2InvalidResponseError):
        GeminiAgent2Provider(api_key="k", client=c_bad, max_retries=2, sleep_fn=lambda _: None).analyze(inp)
    assert len(c_bad.models.calls) == 1

    # 3. Missing required fields (no retry)
    c_missing = _FakeGenaiClient([SimpleNamespace(text='{"answer_status": "ANSWERABLE"}')])
    with pytest.raises(Agent2InvalidResponseError):
        GeminiAgent2Provider(api_key="k", client=c_missing, max_retries=2, sleep_fn=lambda _: None).analyze(inp)
    assert len(c_missing.models.calls) == 1

    # 4. Schema-valid but decision-invariant-invalid (ANSWERABLE with no citations)
    bad_invariant = json.dumps({
        "answer_status": "ANSWERABLE",
        "can_answer": True,
        "evidence_sufficiency": "SUFFICIENT",
        "assistant_reply": "Open 8 to 10.",
        "citations": [],
    })
    c_inv = _FakeGenaiClient([SimpleNamespace(text=bad_invariant)])
    with pytest.raises(Agent2InvalidResponseError):
        GeminiAgent2Provider(api_key="k", client=c_inv, max_retries=2, sleep_fn=lambda _: None).analyze(inp)
    assert len(c_inv.models.calls) == 1


def test_agent2_provider_timeouts_rate_limits_and_failed_callback_mapping() -> None:
    case, _ = _case_by_id("01_fully_answerable")
    inp = case.agent2_input

    # 1. Timeout retries then raises Agent2TimeoutError
    c_to = _FakeGenaiClient([TimeoutError("timed out")])
    p_to = GeminiAgent2Provider(api_key="k", client=c_to, max_retries=2, sleep_fn=lambda _: None)
    with pytest.raises(Agent2TimeoutError) as exc_to:
        p_to.analyze(inp)
    assert len(c_to.models.calls) == 3
    cb_fail = provider_error_to_failed_callback(inp, exc_to.value)
    assert cb_fail.processing_status == ProcessingStatus.FAILED
    assert cb_fail.error_message == "Agent 2 provider failure (Agent2TimeoutError)"

    # 2. 429 rate limit retries then raises Agent2RateLimitError
    c_429 = _FakeGenaiClient([_api_error(429, "quota")])
    p_429 = GeminiAgent2Provider(api_key="k", client=c_429, max_retries=1, sleep_fn=lambda _: None)
    with pytest.raises(Agent2RateLimitError):
        p_429.analyze(inp)
    assert len(c_429.models.calls) == 2

    # 3. 503 transient server error retries then raises Agent2TransientError
    c_503 = _FakeGenaiClient([_api_error(503, "unavailable")])
    p_503 = GeminiAgent2Provider(api_key="k", client=c_503, max_retries=1, sleep_fn=lambda _: None)
    with pytest.raises(Agent2TransientError):
        p_503.analyze(inp)
    assert len(c_503.models.calls) == 2

    # 4. 401 auth error fails fast without retry
    c_401 = _FakeGenaiClient([_api_error(401, "unauthorized")])
    p_401 = GeminiAgent2Provider(api_key="k", client=c_401, max_retries=2, sleep_fn=lambda _: None)
    with pytest.raises(Agent2ConfigurationError):
        p_401.analyze(inp)
    assert len(c_401.models.calls) == 1


def test_agent2_provider_infrastructure_failure_short_circuits_to_retrieval_failed() -> None:
    case, _ = _case_by_id("16_retrieval_infra_failure")
    fake_client = _FakeGenaiClient([])  # Must not even call Gemini
    provider = GeminiAgent2Provider(api_key="k", client=fake_client)
    out = provider.analyze(case.agent2_input)
    assert out.answer_status == Agent2AnswerStatus.RETRIEVAL_FAILED
    assert out.can_answer is False
    assert len(fake_client.models.calls) == 0
    cb = out.to_callback_request(case.agent2_input)
    assert cb.processing_status == ProcessingStatus.FAILED


def test_agent2_provider_sensitive_confidential_and_multiple_request_invariants() -> None:
    # Sensitive grievance attempting ordinary routing -> Agent2InvalidResponseError
    c10, _ = _case_by_id("10_sensitive_grievance")
    bad_conf = json.dumps({
        "answer_status": "CONFIDENTIAL_ROUTE_REQUIRED",
        "can_answer": False,
        "evidence_sufficiency": "NOT_APPLICABLE",
        "requires_human_intervention": True,
        "is_sensitive": True,
        "recommended_category_code": "WIFI_OUTAGE",
        "recommended_department_code": "IT_SUPPORT",
        "proposed_title": "Test",
        "assistant_reply": "Draft",
    })
    with pytest.raises(Agent2InvalidResponseError):
        GeminiAgent2Provider(
            api_key="k",
            client=_FakeGenaiClient([SimpleNamespace(text=bad_conf)]),
            sleep_fn=lambda _: None,
        ).analyze(c10.agent2_input)

    # Agent 1 sensitive=True + Agent 2 sensitive=False -> preserved True
    c19, raw19 = _case_by_id("19_agent1_sensitive_preserved")
    out19 = GeminiAgent2Provider(
        api_key="k",
        client=_FakeGenaiClient([SimpleNamespace(text=raw19)]),
        sleep_fn=lambda _: None,
    ).analyze(c19.agent2_input)
    assert out19.is_sensitive is True

    # Multiple requests -> single-request escalation rejected; CLARIFICATION_REQUIRED accepted
    c14, raw14 = _case_by_id("14_multiple_requests_to_agent2")
    bad_multi = json.dumps({
        "answer_status": "HUMAN_ESCALATION",
        "can_answer": False,
        "evidence_sufficiency": "NOT_APPLICABLE",
        "requires_human_intervention": True,
        "recommended_category_code": "HOSTEL_MAINT",
        "recommended_department_code": "HOSTEL_OPS",
        "proposed_title": "AC repair",
        "assistant_reply": "Draft",
    })
    with pytest.raises(Agent2InvalidResponseError):
        GeminiAgent2Provider(
            api_key="k",
            client=_FakeGenaiClient([SimpleNamespace(text=bad_multi)]),
            sleep_fn=lambda _: None,
        ).analyze(c14.agent2_input)

    out14 = GeminiAgent2Provider(
        api_key="k",
        client=_FakeGenaiClient([SimpleNamespace(text=raw14)]),
        sleep_fn=lambda _: None,
    ).analyze(c14.agent2_input)
    assert out14.answer_status == Agent2AnswerStatus.CLARIFICATION_REQUIRED
    assert out14.needs_clarification is True


def test_evaluator_distinguishes_provider_failures_invalid_outputs_and_valid_incorrect() -> None:
    c1, _ = _case_by_id("01_fully_answerable")
    c2, _ = _case_by_id("02_no_knowledge_found")
    c3, _ = _case_by_id("03_partially_answerable")

    wrong_valid = json.dumps({
        "answer_status": "NO_KNOWLEDGE_FOUND",
        "can_answer": False,
        "evidence_sufficiency": "NONE",
        "assistant_reply": "None",
    })
    fake_client = _FakeGenaiClient([
        _api_error(429, "rate limit"),          # c1 -> provider_failure
        SimpleNamespace(text="{bad-json"),      # c2 -> invalid_output
        SimpleNamespace(text=wrong_valid),      # c3 -> valid_but_incorrect
    ])
    provider = GeminiAgent2Provider(api_key="k", client=fake_client, max_retries=0, sleep_fn=lambda _: None)
    report = evaluate_agent2_provider(provider, [c1, c2, c3])

    assert report.total_scenarios == 3
    assert report.live_model_cases == 3
    assert report.short_circuited_cases == 0
    assert report.provider_failures == 1
    assert report.invalid_outputs == 1
    assert report.valid_but_incorrect == 1
    assert report.successful_responses == 1
    assert report.live_model_accuracy == 0.0


def test_agent2_provider_disables_sdk_retries_applies_timeout_and_caps_backoff(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class _CapturingClient:
        def __init__(self, *, api_key: str, http_options: Any) -> None:
            captured["api_key"] = api_key
            captured["http_options"] = http_options

    monkeypatch.setattr("app.agents.agent2.provider.genai.Client", _CapturingClient)
    p = GeminiAgent2Provider(api_key="test-key", timeout_seconds=12.5)
    p._get_client()

    opts = captured["http_options"]
    assert opts.timeout == 12500
    assert opts.retry_options is not None
    assert opts.retry_options.attempts == 1

    # Verify 422 fails fast and backoff delays are bounded (<= 8.0s)
    case, _ = _case_by_id("01_fully_answerable")
    c_422 = _FakeGenaiClient([_api_error(422, "unprocessable")])
    with pytest.raises(Agent2ConfigurationError):
        GeminiAgent2Provider(api_key="k", client=c_422, max_retries=2, sleep_fn=lambda _: None).analyze(
            case.agent2_input
        )
    assert len(c_422.models.calls) == 1

    sleeps: list[float] = []
    c_500 = _FakeGenaiClient([_api_error(500, "err")])
    with pytest.raises(Agent2TransientError):
        GeminiAgent2Provider(
            api_key="k", client=c_500, max_retries=5, sleep_fn=sleeps.append
        ).analyze(case.agent2_input)
    assert sleeps == [0.5, 1.0, 2.0, 4.0, 8.0]
    assert max(sleeps) <= 8.0


def test_confidential_route_available_vs_unavailable_and_short_circuit_accounting() -> None:
    # 1. Valid confidential route via HUMAN_ESCALATION + is_sensitive=True
    c10, raw10 = _case_by_id("10_sensitive_grievance")
    p_ok = GeminiAgent2Provider(
        api_key="k",
        client=_FakeGenaiClient([SimpleNamespace(text=raw10)]),
        sleep_fn=lambda _: None,
    )
    out10 = p_ok.analyze(c10.agent2_input)
    assert out10.answer_status == Agent2AnswerStatus.HUMAN_ESCALATION
    assert out10.is_sensitive is True
    cb10 = out10.to_callback_request(c10.agent2_input)
    assert cb10.answer_status == "ESCALATE_TO_TICKET"
    assert cb10.is_sensitive is True
    assert cb10.recommended_category_code == "HARASSMENT"

    # 2. Unavailable confidential route -> CONFIDENTIAL_ROUTE_REQUIRED, no ordinary fallback
    raw_unavail = json.dumps({
        "answer_status": "CONFIDENTIAL_ROUTE_REQUIRED",
        "can_answer": False,
        "evidence_sufficiency": "NOT_APPLICABLE",
        "requires_human_intervention": False,
        "is_sensitive": True,
        "recommended_category_code": None,
        "recommended_department_code": None,
        "assistant_reply": "Please contact the confidential grievance office directly.",
    })
    out_unavail = GeminiAgent2Provider(
        api_key="k",
        client=_FakeGenaiClient([SimpleNamespace(text=raw_unavail)]),
        sleep_fn=lambda _: None,
    ).analyze(c10.agent2_input)
    cb_unavail = out_unavail.to_callback_request(c10.agent2_input)
    assert cb_unavail.answer_status == "CONFIDENTIAL_ROUTE_UNAVAILABLE"
    assert cb_unavail.requires_human_intervention is False
    assert cb_unavail.recommended_category_code is None

    # 3. Short-circuit (scenario 16) excluded from live_model_cases and avg_latency_ms
    c1, raw1 = _case_by_id("01_fully_answerable")
    c16, _ = _case_by_id("16_retrieval_infra_failure")
    p_mix = GeminiAgent2Provider(
        api_key="k",
        client=_FakeGenaiClient([SimpleNamespace(text=raw1)]),
        sleep_fn=lambda _: None,
    )
    rep = evaluate_agent2_provider(p_mix, [c1, c16])
    assert rep.total_scenarios == 2
    assert rep.live_model_cases == 1
    assert rep.short_circuited_cases == 1
    assert rep.short_circuited_correct == 1
    assert rep.live_model_accuracy == 1.0
    assert rep.end_to_end_correctness_rate == 1.0
    assert rep.avg_latency_ms > 0.0
