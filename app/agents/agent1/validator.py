from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.agents.agent1.schemas import (
    Agent1ExtractedFieldPair,
    Agent1NormalizedOutput,
    Agent1StructuredOutput,
    ExtractedFieldValue,
)
from app.modules.departments.schemas import TaxonomyResponse


class Agent1OutputValidationError(ValueError):
    """Raised when Agent 1 output fails structural or policy validation."""


class TaxonomyValidationError(Agent1OutputValidationError):
    """Raised when Agent 1 category/department recommendations violate active taxonomy."""


def validate_taxonomy_recommendation(
    category_code: str | None,
    department_code: str | None,
    taxonomy: TaxonomyResponse,
) -> tuple[str | None, str | None]:
    """Validate category and owning department against the active FastAPI taxonomy."""
    cat_code = category_code.strip() if isinstance(category_code, str) and category_code.strip() else None
    dept_code = department_code.strip() if isinstance(department_code, str) and department_code.strip() else None

    if cat_code is None and dept_code is None:
        return None, None

    dept_map = {d.code: d for d in taxonomy.departments}
    cat_owner_map: dict[str, str] = {}
    for dept in taxonomy.departments:
        for cat in dept.categories:
            cat_owner_map[cat.code] = dept.code

    if cat_code is not None:
        owner_dept = cat_owner_map.get(cat_code)
        if owner_dept is None:
            raise TaxonomyValidationError(
                f"Recommended category_code '{cat_code}' is not in active taxonomy"
            )
        if dept_code is not None and dept_code != owner_dept:
            raise TaxonomyValidationError(
                f"Department '{dept_code}' does not own category '{cat_code}' (owner: '{owner_dept}')"
            )
        return cat_code, owner_dept

    # Only department_code provided
    assert dept_code is not None
    if dept_code not in dept_map:
        raise TaxonomyValidationError(
            f"Recommended department_code '{dept_code}' is not in active taxonomy"
        )
    return None, dept_code


def _pairs_to_dict(
    raw_fields: list[Agent1ExtractedFieldPair] | dict[str, ExtractedFieldValue] | None,
) -> dict[str, ExtractedFieldValue] | None:
    if raw_fields is None:
        return None
    if isinstance(raw_fields, dict):
        return raw_fields
    result: dict[str, ExtractedFieldValue] = {}
    seen_lower: set[str] = set()
    for pair in raw_fields:
        key_clean = pair.key.strip()
        key_lower = key_clean.lower()
        if key_clean in result or key_lower in seen_lower:
            raise Agent1OutputValidationError(f"Duplicate extracted_fields key '{pair.key}'")
        seen_lower.add(key_lower)
        result[key_clean] = pair.value
    return result


def normalize_and_validate_agent1_output(
    raw: Agent1StructuredOutput | dict[str, Any] | str,
    taxonomy: TaxonomyResponse,
) -> Agent1NormalizedOutput:
    """Parse, normalize, and validate Agent 1 output against schema and active taxonomy."""
    try:
        if isinstance(raw, str):
            parsed_json = json.loads(raw, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"Non-finite constant {c}")))
            structured = Agent1StructuredOutput.model_validate(parsed_json)
        elif isinstance(raw, dict):
            structured = Agent1StructuredOutput.model_validate(raw)
        else:
            structured = raw
    except (ValidationError, ValueError, TypeError) as exc:
        raise Agent1OutputValidationError(f"Invalid Agent 1 structured output: {exc}") from exc

    fields_dict = _pairs_to_dict(structured.extracted_fields)
    rec_cat, rec_dept = validate_taxonomy_recommendation(
        structured.recommended_category_code,
        structured.recommended_department_code,
        taxonomy,
    )

    try:
        return Agent1NormalizedOutput(
            primary_request_type=structured.primary_request_type,
            intent=structured.intent.strip() if structured.intent else None,
            intent_confidence=structured.intent_confidence,
            extracted_fields=fields_dict,
            multiple_requests_detected=structured.multiple_requests_detected,
            needs_clarification=structured.needs_clarification,
            clarification_questions=structured.clarification_questions,
            missing_information=structured.missing_information,
            is_sensitive=structured.is_sensitive,
            recommended_category_code=rec_cat,
            recommended_department_code=rec_dept,
        )
    except ValidationError as exc:
        raise Agent1OutputValidationError(f"Agent 1 output failed contract validation: {exc}") from exc
