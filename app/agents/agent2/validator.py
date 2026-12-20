from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError

from app.agents.agent1.validator import (
    TaxonomyValidationError,
    validate_taxonomy_recommendation,
)
from app.agents.agent2.schemas import (
    Agent2AnswerStatus,
    Agent2CitationSelection,
    Agent2Input,
    Agent2NormalizedOutput,
    Agent2StructuredOutput,
    EvidenceSufficiency,
    RetrievalOutcome,
)
from app.modules.ai_conversations.schemas import SourceReference
from app.modules.departments.schemas import TaxonomyResponse
from app.modules.knowledge.schemas import KnowledgeSearchHit


class Agent2OutputValidationError(ValueError):
    """Raised when Agent 2 output fails structural, provenance, or policy validation."""


class Agent2CitationError(Agent2OutputValidationError):
    """Raised when Agent 2 cites unknown chunks or fabricated excerpts."""


class Agent2ConfidentialRoutingError(Agent2OutputValidationError):
    """Raised when a sensitive request attempts non-confidential routing."""


def _validate_confidential_taxonomy(
    category_code: str | None,
    department_code: str | None,
    taxonomy: TaxonomyResponse,
) -> bool:
    """Validate confidential flags when a category/department is selected. Returns True if confidential."""
    if category_code is None and department_code is None:
        return False

    dept_map = {d.code: d for d in taxonomy.departments}
    cat_map = {
        cat.code: (cat, dept)
        for dept in taxonomy.departments
        for cat in dept.categories
    }

    if category_code is not None:
        cat, dept = cat_map[category_code]
        if cat.requires_confidential_handling and not dept.is_confidential_handler:
            raise Agent2ConfidentialRoutingError(
                f"Confidential category '{cat.code}' belongs to non-confidential department '{dept.code}'"
            )
        return cat.requires_confidential_handling

    assert department_code is not None
    dept = dept_map[department_code]
    return dept.is_confidential_handler


def _resolve_citations(
    citations: list[Agent2CitationSelection],
    hits: list[KnowledgeSearchHit],
) -> list[SourceReference]:
    if not citations:
        return []

    hit_by_chunk = {h.chunk_id: h for h in hits}
    seen_chunks: set[str] = set()
    resolved: list[SourceReference] = []

    for sel in citations:
        hit = hit_by_chunk.get(sel.chunk_id)
        if hit is None:
            raise Agent2CitationError(
                f"Cited chunk_id '{sel.chunk_id}' is not present in retrieval.hits"
            )
        if sel.chunk_id in seen_chunks:
            continue
        seen_chunks.add(sel.chunk_id)

        clean_excerpt: str | None = None
        if sel.excerpt is not None and sel.excerpt.strip():
            norm_excerpt = " ".join(sel.excerpt.split())
            norm_content = " ".join(hit.content.split())
            if norm_excerpt not in norm_content:
                raise Agent2CitationError(
                    f"Cited excerpt for chunk_id '{sel.chunk_id}' does not match retrieved chunk content"
                )
            clean_excerpt = sel.excerpt.strip()

        resolved.append(
            SourceReference(
                chunk_id=hit.chunk_id,
                document_id=hit.document_id,
                title=hit.document_title,
                chunk_index=hit.chunk_index,
                source_uri=hit.source_uri,
                version=hit.version,
                similarity_score=hit.similarity_score,
                excerpt=clean_excerpt,
            )
        )
    return resolved


def _validate_decision_invariants(
    structured: Agent2StructuredOutput,
    *,
    agent2_input: Agent2Input,
    source_references: list[SourceReference],
    effective_is_sensitive: bool,
    rec_cat: str | None,
    rec_dept: str | None,
    taxonomy: TaxonomyResponse,
) -> None:
    status = structured.answer_status
    reply_ok = bool(structured.assistant_reply and structured.assistant_reply.strip())
    retrieval_outcome = agent2_input.retrieval.outcome

    # 1. Retrieval infrastructure failure must stay RETRIEVAL_FAILED
    if retrieval_outcome == RetrievalOutcome.INFRASTRUCTURE_FAILURE:
        if status != Agent2AnswerStatus.RETRIEVAL_FAILED:
            raise Agent2OutputValidationError(
                "INFRASTRUCTURE_FAILURE retrieval must produce answer_status=RETRIEVAL_FAILED"
            )
    if status == Agent2AnswerStatus.RETRIEVAL_FAILED:
        if retrieval_outcome != RetrievalOutcome.INFRASTRUCTURE_FAILURE:
            raise Agent2OutputValidationError(
                "RETRIEVAL_FAILED is only valid when retrieval.outcome is INFRASTRUCTURE_FAILURE"
            )
        if structured.can_answer or source_references:
            raise Agent2OutputValidationError(
                "RETRIEVAL_FAILED must have can_answer=False and no source_references"
            )
        return

    # 2. Multiple independent requests must not silently collapse into one handled request
    if agent2_input.agent1_output.multiple_requests_detected and status not in (
        Agent2AnswerStatus.CLARIFICATION_REQUIRED,
        Agent2AnswerStatus.RETRIEVAL_FAILED,
    ):
        raise Agent2OutputValidationError(
            "Multiple independent requests require CLARIFICATION_REQUIRED rather than single-request handling"
        )

    # 3. Clarification vs escalation / answering mutual exclusions
    if structured.needs_clarification:
        if status != Agent2AnswerStatus.CLARIFICATION_REQUIRED:
            raise Agent2OutputValidationError(
                "needs_clarification=True requires answer_status=CLARIFICATION_REQUIRED"
            )
        if structured.can_answer or structured.requires_human_intervention:
            raise Agent2OutputValidationError(
                "Clarification turns cannot set can_answer=True or requires_human_intervention=True"
            )
        if not structured.clarification_questions:
            raise Agent2OutputValidationError(
                "CLARIFICATION_REQUIRED requires at least one clarification question"
            )
        if not reply_ok:
            raise Agent2OutputValidationError("CLARIFICATION_REQUIRED requires a non-empty assistant_reply")
        return

    if status == Agent2AnswerStatus.CLARIFICATION_REQUIRED:
        raise Agent2OutputValidationError(
            "answer_status=CLARIFICATION_REQUIRED requires needs_clarification=True"
        )

    # 3. Answerable / Partially Answerable
    if status == Agent2AnswerStatus.ANSWERABLE:
        if not structured.can_answer or structured.evidence_sufficiency != EvidenceSufficiency.SUFFICIENT:
            raise Agent2OutputValidationError(
                "ANSWERABLE requires can_answer=True and evidence_sufficiency=SUFFICIENT"
            )
        if structured.evidence_conflict_detected:
            raise Agent2OutputValidationError("ANSWERABLE cannot have evidence_conflict_detected=True")
        if not source_references or not reply_ok:
            raise Agent2OutputValidationError(
                "ANSWERABLE requires at least one verified citation and a non-empty assistant_reply"
            )

    elif status == Agent2AnswerStatus.PARTIALLY_ANSWERABLE:
        if not structured.can_answer or structured.evidence_sufficiency != EvidenceSufficiency.PARTIAL:
            raise Agent2OutputValidationError(
                "PARTIALLY_ANSWERABLE requires can_answer=True and evidence_sufficiency=PARTIAL"
            )
        if not source_references or not reply_ok:
            raise Agent2OutputValidationError(
                "PARTIALLY_ANSWERABLE requires at least one verified citation and a non-empty assistant_reply"
            )

    # 4. Insufficient / No Knowledge / Out of Scope
    elif status == Agent2AnswerStatus.NO_KNOWLEDGE_FOUND:
        if structured.can_answer or source_references:
            raise Agent2OutputValidationError(
                "NO_KNOWLEDGE_FOUND requires can_answer=False and no source_references"
            )
        if structured.evidence_sufficiency not in (EvidenceSufficiency.NONE, EvidenceSufficiency.INSUFFICIENT):
            raise Agent2OutputValidationError(
                "NO_KNOWLEDGE_FOUND requires evidence_sufficiency NONE or INSUFFICIENT"
            )

    elif status == Agent2AnswerStatus.INSUFFICIENT_EVIDENCE:
        if structured.can_answer:
            raise Agent2OutputValidationError("INSUFFICIENT_EVIDENCE requires can_answer=False")
        if structured.evidence_sufficiency not in (
            EvidenceSufficiency.INSUFFICIENT,
            EvidenceSufficiency.NONE,
            EvidenceSufficiency.PARTIAL,
        ):
            raise Agent2OutputValidationError(
                "INSUFFICIENT_EVIDENCE requires INSUFFICIENT, NONE, or PARTIAL evidence_sufficiency"
            )

    elif status == Agent2AnswerStatus.OUT_OF_SCOPE:
        if structured.can_answer or source_references:
            raise Agent2OutputValidationError(
                "OUT_OF_SCOPE requires can_answer=False and no source_references"
            )
        if structured.evidence_sufficiency not in (
            EvidenceSufficiency.NONE,
            EvidenceSufficiency.NOT_APPLICABLE,
        ):
            raise Agent2OutputValidationError(
                "OUT_OF_SCOPE requires evidence_sufficiency NONE or NOT_APPLICABLE"
            )

    # 5. Conflicting evidence
    elif status == Agent2AnswerStatus.CONFLICTING_EVIDENCE:
        if (
            not structured.evidence_conflict_detected
            or structured.evidence_sufficiency != EvidenceSufficiency.CONFLICTING
            or structured.can_answer
        ):
            raise Agent2OutputValidationError(
                "CONFLICTING_EVIDENCE requires evidence_conflict_detected=True, "
                "evidence_sufficiency=CONFLICTING, and can_answer=False"
            )
        if not structured.conflicting_document_ids or len(structured.conflicting_document_ids) < 2:
            raise Agent2OutputValidationError(
                "CONFLICTING_EVIDENCE requires at least 2 conflicting_document_ids"
            )

    # 6. Human escalation & Confidential routing
    elif status == Agent2AnswerStatus.HUMAN_ESCALATION:
        if not structured.requires_human_intervention:
            raise Agent2OutputValidationError("HUMAN_ESCALATION requires requires_human_intervention=True")
        if rec_cat is None or rec_dept is None:
            raise Agent2OutputValidationError(
                "HUMAN_ESCALATION requires valid recommended_category_code and recommended_department_code"
            )
        if not (structured.proposed_title and structured.proposed_title.strip()):
            raise Agent2OutputValidationError("HUMAN_ESCALATION requires proposed_title")

    elif status == Agent2AnswerStatus.CONFIDENTIAL_ROUTE_REQUIRED:
        if not effective_is_sensitive:
            raise Agent2OutputValidationError(
                "CONFIDENTIAL_ROUTE_REQUIRED requires is_sensitive=True"
            )

    # 7. Confidential taxonomy invariant (applies whenever effective_is_sensitive is True)
    if effective_is_sensitive and (rec_cat is not None or rec_dept is not None):
        dept_map = {d.code: d for d in taxonomy.departments}
        cat_map = {
            cat.code: (cat, dept)
            for dept in taxonomy.departments
            for cat in dept.categories
        }
        if rec_cat is not None:
            cat, dept = cat_map[rec_cat]
            if not cat.requires_confidential_handling or not dept.is_confidential_handler:
                raise Agent2ConfidentialRoutingError(
                    "Sensitive request cannot route to a non-confidential category or department"
                )
        elif rec_dept is not None and not dept_map[rec_dept].is_confidential_handler:
            raise Agent2ConfidentialRoutingError(
                "Sensitive request cannot route to a non-confidential department"
            )


def normalize_and_validate_agent2_output(
    raw: Agent2StructuredOutput | dict[str, Any] | str,
    agent2_input: Agent2Input,
) -> Agent2NormalizedOutput:
    """Parse, normalize, and validate Agent 2 output against schema, provenance, and policy."""
    try:
        if isinstance(raw, str):
            parsed_json = json.loads(
                raw,
                parse_constant=lambda c: (_ for _ in ()).throw(
                    ValueError(f"Non-finite constant {c}")
                ),
            )
            structured = Agent2StructuredOutput.model_validate(parsed_json)
        elif isinstance(raw, dict):
            structured = Agent2StructuredOutput.model_validate(raw)
        else:
            structured = raw
    except (ValidationError, ValueError, TypeError) as exc:
        raise Agent2OutputValidationError(f"Invalid Agent 2 structured output: {exc}") from exc

    try:
        rec_cat, rec_dept = validate_taxonomy_recommendation(
            structured.recommended_category_code,
            structured.recommended_department_code,
            agent2_input.taxonomy,
        )
    except TaxonomyValidationError as exc:
        raise Agent2OutputValidationError(str(exc)) from exc

    cat_is_confidential = _validate_confidential_taxonomy(
        rec_cat, rec_dept, agent2_input.taxonomy
    )
    effective_is_sensitive = (
        agent2_input.agent1_output.is_sensitive
        or structured.is_sensitive
        or cat_is_confidential
    )

    source_references = _resolve_citations(
        structured.citations, agent2_input.retrieval.hits
    )

    conflicting_doc_ids: list[str] | None = None
    if structured.conflicting_document_ids:
        hit_doc_ids = {h.document_id for h in agent2_input.retrieval.hits}
        cleaned_ids: list[str] = []
        for doc_id in structured.conflicting_document_ids:
            s_id = doc_id.strip()
            if s_id not in hit_doc_ids:
                raise Agent2CitationError(
                    f"Conflicting document_id '{s_id}' is not present in retrieval.hits"
                )
            if s_id not in cleaned_ids:
                cleaned_ids.append(s_id)
        conflicting_doc_ids = cleaned_ids

    _validate_decision_invariants(
        structured,
        agent2_input=agent2_input,
        source_references=source_references,
        effective_is_sensitive=effective_is_sensitive,
        rec_cat=rec_cat,
        rec_dept=rec_dept,
        taxonomy=agent2_input.taxonomy,
    )

    try:
        return Agent2NormalizedOutput(
            answer_status=structured.answer_status,
            can_answer=structured.can_answer,
            evidence_sufficiency=structured.evidence_sufficiency,
            evidence_confidence=structured.evidence_confidence,
            evidence_conflict_detected=structured.evidence_conflict_detected,
            assistant_reply=structured.assistant_reply.strip() if structured.assistant_reply else None,
            needs_clarification=structured.needs_clarification,
            clarification_questions=structured.clarification_questions,
            missing_information=structured.missing_information,
            requires_human_intervention=structured.requires_human_intervention,
            is_sensitive=effective_is_sensitive,
            recommended_category_code=rec_cat,
            recommended_department_code=rec_dept,
            proposed_title=structured.proposed_title.strip() if structured.proposed_title else None,
            proposed_description=(
                structured.proposed_description.strip() if structured.proposed_description else None
            ),
            proposed_priority=structured.proposed_priority,
            source_references=source_references,
            conflicting_document_ids=conflicting_doc_ids,
        )
    except ValidationError as exc:
        raise Agent2OutputValidationError(f"Agent 2 normalization error: {exc}") from exc
