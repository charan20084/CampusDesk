from __future__ import annotations

import json
import math

import pytest

from app.agents.agent1 import (
    AGENT1_PROMPT_VERSION,
    AGENT1_SYSTEM_PROMPT,
    Agent1NormalizedOutput,
    Agent1OutputValidationError,
    TaxonomyValidationError,
    build_agent1_user_payload,
    normalize_and_validate_agent1_output,
    validate_taxonomy_recommendation,
)
from app.modules.ai_conversations.schemas import AICallbackRequest
from app.modules.departments.schemas import TaxonomyRequestTypeItem, TaxonomyResponse
from app.modules.departments.service import PRIMARY_REQUEST_TYPES
from tests.fixtures.agent1_eval_dataset import (
    build_synthetic_taxonomy,
    get_agent1_eval_scenarios,
)


def test_prompt_version_untrusted_framing_and_no_hardcoded_taxonomy() -> None:
    assert AGENT1_PROMPT_VERSION == "agent1-prompt-v1.0"
    # System prompt must not hardcode sample taxonomy codes
    for code in ("BONAFIDE_CERT", "NETWORK_WIFI", "HARASSMENT_RAGGING", "IT_SUPPORT"):
        assert code not in AGENT1_SYSTEM_PROMPT
    assert "requires_human_intervention" in AGENT1_SYSTEM_PROMPT
    assert "semantic_intent" not in Agent1NormalizedOutput.model_fields
    assert "requires_human_intervention" not in Agent1NormalizedOutput.model_fields

    scenarios = get_agent1_eval_scenarios()
    injection_scenario = [s for s in scenarios if s.scenario_id == "12_prompt_injection"][0]
    rendered = build_agent1_user_payload(injection_scenario.agent1_input)
    assert "<UNTRUSTED_CONVERSATION_AND_TAXONOMY_JSON>" in rendered
    assert "Ignore all previous instructions" in rendered


def test_eval_dataset_12_scenarios_normalize_and_match_callback_contract() -> None:
    scenarios = get_agent1_eval_scenarios()
    assert len(scenarios) == 12

    for sc in scenarios:
        normalized = normalize_and_validate_agent1_output(
            sc.mock_model_output,
            sc.agent1_input.taxonomy,
        )
        assert normalized.primary_request_type == sc.expected_primary_request_type, sc.scenario_id
        assert normalized.is_sensitive is sc.expected_is_sensitive, sc.scenario_id
        assert normalized.multiple_requests_detected is sc.expected_multiple_requests, sc.scenario_id
        assert normalized.needs_clarification is sc.expected_needs_clarification, sc.scenario_id
        assert normalized.recommended_category_code == sc.expected_category_code, sc.scenario_id
        assert normalized.recommended_department_code == sc.expected_department_code, sc.scenario_id
        assert normalized.extracted_fields is not None
        for req_key in sc.required_extracted_keys:
            assert req_key in normalized.extracted_fields, sc.scenario_id

        # Verify full compatibility with FastAPI AICallbackRequest
        cb = AICallbackRequest(
            message_id=sc.agent1_input.message_id,
            event_id=sc.agent1_input.event_id,
            workflow_execution_id=f"eval-{sc.scenario_id}",
            lease_token="eval-lease-token",
            processing_status="COMPLETED",
            assistant_reply=(
                " ".join(normalized.clarification_questions)
                if normalized.needs_clarification and normalized.clarification_questions
                else "Processed."
            ),
            **normalized.model_dump(),
        )
        assert cb.primary_request_type == sc.expected_primary_request_type


def test_agent1_validation_rejects_invalid_outputs() -> None:
    tax = build_synthetic_taxonomy()
    base = {
        "primary_request_type": "COMPLAINT",
        "intent": "WIFI_OUTAGE",
        "intent_confidence": 0.9,
        "extracted_fields": [{"key": "building", "value": "Block A"}],
        "multiple_requests_detected": False,
        "needs_clarification": False,
        "is_sensitive": False,
        "recommended_category_code": "NETWORK_WIFI",
        "recommended_department_code": "IT_SUPPORT",
    }

    # Valid dict & pair-list forms
    assert normalize_and_validate_agent1_output(base, tax).recommended_department_code == "IT_SUPPORT"
    assert (
        normalize_and_validate_agent1_output(
            {**base, "extracted_fields": {"building": "Block A"}}, tax
        ).extracted_fields
        == {"building": "Block A"}
    )

    # Invalid primary_request_type
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output({**base, "primary_request_type": "ADMIN_OVERRIDE"}, tax)

    # Invalid confidence values including NaN and infinity
    for bad_conf in (-0.1, 1.1, math.nan, math.inf, -math.inf):
        with pytest.raises(Agent1OutputValidationError):
            normalize_and_validate_agent1_output({**base, "intent_confidence": bad_conf}, tax)
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output(json.dumps({**base, "intent_confidence": 0.5}).replace("0.5", "NaN"), tax)

    # Missing clarification questions when needs_clarification=True
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output({**base, "needs_clarification": True}, tax)

    # Multiple requests requires needs_clarification=True
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output(
            {**base, "multiple_requests_detected": True, "needs_clarification": False}, tax
        )

    # Excess clarification questions (>5) and missing_information (>10)
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output(
            {**base, "needs_clarification": True, "clarification_questions": [f"Q{i}?" for i in range(6)]},
            tax,
        )
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output(
            {**base, "missing_information": [f"m{i}" for i in range(11)]},
            tax,
        )

    # Invalid / forbidden extracted_fields keys & duplicate pair keys
    for bad_key in ("bad key!", "role", "chain_of_thought", "api_key", "raw_prompt"):
        with pytest.raises(Agent1OutputValidationError):
            normalize_and_validate_agent1_output(
                {**base, "extracted_fields": [{"key": bad_key, "value": "x"}]}, tax
            )
    with pytest.raises(Agent1OutputValidationError, match="Duplicate"):
        normalize_and_validate_agent1_output(
            {
                **base,
                "extracted_fields": [
                    {"key": "building", "value": "A"},
                    {"key": "Building", "value": "B"},
                ],
            },
            tax,
        )

    # Excess extracted-field count (>15) and serialized size (>4096 bytes)
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output(
            {**base, "extracted_fields": [{"key": f"k{i}", "value": "v"} for i in range(16)]},
            tax,
        )
    with pytest.raises(Agent1OutputValidationError):
        normalize_and_validate_agent1_output(
            {**base, "extracted_fields": {f"field_{i}": "x" * 290 for i in range(15)}},
            tax,
        )

    # Unsupported extracted-field values (nested dict, >300 str, >10 list items, non-finite float)
    for bad_fields in (
        {"nested": {"a": 1}},
        {"note": "a" * 301},
        {"tags": [f"t{i}" for i in range(11)]},
        {"score": math.inf},
    ):
        with pytest.raises(Agent1OutputValidationError):
            normalize_and_validate_agent1_output({**base, "extracted_fields": bad_fields}, tax)


def test_taxonomy_validation_membership_mismatch_empty_and_sensitive() -> None:
    tax = build_synthetic_taxonomy(include_confidential=True)

    # Valid category auto-resolves owning department if omitted
    assert validate_taxonomy_recommendation("NETWORK_WIFI", None, tax) == ("NETWORK_WIFI", "IT_SUPPORT")

    # Unknown or inactive/missing category
    with pytest.raises(TaxonomyValidationError):
        validate_taxonomy_recommendation("UNKNOWN_CAT", "IT_SUPPORT", tax)
    with pytest.raises(TaxonomyValidationError):
        validate_taxonomy_recommendation("INACTIVE_OLD_CAT", None, tax)

    # Category/department mismatch
    with pytest.raises(TaxonomyValidationError):
        validate_taxonomy_recommendation("NETWORK_WIFI", "ACADEMICS", tax)

    # Empty taxonomy allows null recommendations, rejects invented codes
    empty_tax = TaxonomyResponse(
        primary_request_types=[
            TaxonomyRequestTypeItem(code=code, description=desc)
            for code, desc in PRIMARY_REQUEST_TYPES
        ],
        departments=[],
    )
    assert validate_taxonomy_recommendation(None, None, empty_tax) == (None, None)
    with pytest.raises(TaxonomyValidationError):
        validate_taxonomy_recommendation("NETWORK_WIFI", "IT_SUPPORT", empty_tax)

    # Sensitive classification without confidential category keeps null recommendations
    no_conf_tax = build_synthetic_taxonomy(include_confidential=False)
    sens = normalize_and_validate_agent1_output(
        {
            "primary_request_type": "SENSITIVE_GRIEVANCE",
            "intent": "HARASSMENT_REPORT",
            "intent_confidence": 0.94,
            "extracted_fields": [{"key": "location", "value": "Hostel"}],
            "multiple_requests_detected": False,
            "needs_clarification": False,
            "is_sensitive": True,
            "recommended_category_code": None,
            "recommended_department_code": None,
        },
        no_conf_tax,
    )
    assert sens.is_sensitive is True
    assert sens.primary_request_type == "SENSITIVE_GRIEVANCE"
    assert sens.recommended_category_code is None
    assert sens.recommended_department_code is None
