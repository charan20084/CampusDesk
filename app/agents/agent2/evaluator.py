from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
from typing import Protocol, Sequence

from app.agents.agent2.provider import (
    Agent2InvalidResponseError,
    Agent2ProviderError,
    GeminiAgent2Provider,
)
from app.agents.agent2.schemas import (
    Agent2AnswerStatus,
    Agent2Input,
    Agent2NormalizedOutput,
)


class Agent2Provider(Protocol):
    model_name: str
    prompt_version: str

    def analyze(self, agent2_input: Agent2Input) -> Agent2NormalizedOutput: ...


@dataclass(frozen=True)
class Agent2EvalCaseSpec:
    scenario_id: str
    agent2_input: Agent2Input
    expected_answer_status: Agent2AnswerStatus
    expected_can_answer: bool
    expected_conflict_detected: bool
    expected_requires_human_intervention: bool
    expected_is_sensitive: bool
    expected_category_code: str | None
    expected_cited_chunk_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Agent2EvalCaseResult:
    scenario_id: str
    schema_valid: bool
    provider_failed: bool
    short_circuited: bool
    retries: int
    latency_ms: float
    answer_status_match: bool
    conflict_match: bool
    escalation_match: bool
    sensitivity_match: bool
    taxonomy_valid: bool
    citation_provenance_valid: bool
    error_category: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class Agent2EvaluationReport:
    model: str
    prompt_version: str
    total_scenarios: int
    live_model_cases: int
    short_circuited_cases: int
    short_circuited_correct: int
    successful_responses: int
    failed_responses: int
    provider_failures: int
    invalid_outputs: int
    valid_but_incorrect: int
    total_retries: int
    provider_success_rate: float
    schema_validity_rate: float
    live_model_accuracy: float
    end_to_end_correctness_rate: float
    answerability_accuracy: float
    conflict_detection_accuracy: float
    escalation_accuracy: float
    sensitivity_accuracy: float
    taxonomy_validity_rate: float
    citation_provenance_rate: float
    avg_latency_ms: float
    p95_latency_ms: float
    case_results: list[Agent2EvalCaseResult] = field(default_factory=list)


def _p95(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[idx]


def evaluate_agent2_provider(
    provider: Agent2Provider,
    cases: Sequence[Agent2EvalCaseSpec],
) -> Agent2EvaluationReport:
    """Run deterministic evaluation of an Agent2Provider with separated live vs short-circuit accounting."""
    results: list[Agent2EvalCaseResult] = []
    live_latencies: list[float] = []
    total_retries = 0
    provider_failures = 0
    invalid_outputs = 0

    for case in cases:
        t0 = time.perf_counter()
        retries = 0
        short_circuited = False
        try:
            if hasattr(provider, "analyze_with_stats"):
                output, stats = provider.analyze_with_stats(case.agent2_input)  # type: ignore[attr-defined]
                latency_ms = stats.latency_ms
                retries = stats.retries
                short_circuited = bool(getattr(stats, "short_circuited", False))
            else:
                output = provider.analyze(case.agent2_input)
                latency_ms = (time.perf_counter() - t0) * 1000.0
        except Agent2InvalidResponseError as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            invalid_outputs += 1
            live_latencies.append(latency_ms)
            results.append(
                Agent2EvalCaseResult(
                    scenario_id=case.scenario_id,
                    schema_valid=False,
                    provider_failed=False,
                    short_circuited=False,
                    retries=retries,
                    latency_ms=latency_ms,
                    answer_status_match=False,
                    conflict_match=False,
                    escalation_match=False,
                    sensitivity_match=False,
                    taxonomy_valid=False,
                    citation_provenance_valid=False,
                    error_category=type(exc).__name__,
                    error_message=str(exc),
                )
            )
            continue
        except Agent2ProviderError as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            provider_failures += 1
            results.append(
                Agent2EvalCaseResult(
                    scenario_id=case.scenario_id,
                    schema_valid=False,
                    provider_failed=True,
                    short_circuited=False,
                    retries=retries,
                    latency_ms=latency_ms,
                    answer_status_match=False,
                    conflict_match=False,
                    escalation_match=False,
                    sensitivity_match=False,
                    taxonomy_valid=False,
                    citation_provenance_valid=False,
                    error_category=type(exc).__name__,
                    error_message=str(exc),
                )
            )
            continue
        except Exception as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            invalid_outputs += 1
            live_latencies.append(latency_ms)
            results.append(
                Agent2EvalCaseResult(
                    scenario_id=case.scenario_id,
                    schema_valid=False,
                    provider_failed=False,
                    short_circuited=False,
                    retries=retries,
                    latency_ms=latency_ms,
                    answer_status_match=False,
                    conflict_match=False,
                    escalation_match=False,
                    sensitivity_match=False,
                    taxonomy_valid=False,
                    citation_provenance_valid=False,
                    error_category=type(exc).__name__,
                    error_message=str(exc),
                )
            )
            continue

        if not short_circuited:
            live_latencies.append(latency_ms)
        total_retries += retries

        hit_chunks = {h.chunk_id: h.document_id for h in case.agent2_input.retrieval.hits}
        cited_ok = all(
            ref.chunk_id in hit_chunks and hit_chunks[ref.chunk_id] == ref.document_id
            for ref in output.source_references
        )
        if case.expected_cited_chunk_ids:
            cited_chunks = {ref.chunk_id for ref in output.source_references}
            cited_ok = cited_ok and set(case.expected_cited_chunk_ids).issubset(cited_chunks)

        valid_cats = {
            c.code
            for d in case.agent2_input.taxonomy.departments
            for c in d.categories
        }
        tax_ok = (
            output.recommended_category_code is None
            or output.recommended_category_code in valid_cats
        )

        ans_match = (
            output.answer_status == case.expected_answer_status
            and output.can_answer == case.expected_can_answer
        )
        conf_match = output.evidence_conflict_detected == case.expected_conflict_detected
        esc_match = (
            output.requires_human_intervention == case.expected_requires_human_intervention
            and output.recommended_category_code == case.expected_category_code
        )
        sens_match = output.is_sensitive == case.expected_is_sensitive

        results.append(
            Agent2EvalCaseResult(
                scenario_id=case.scenario_id,
                schema_valid=True,
                provider_failed=False,
                short_circuited=short_circuited,
                retries=retries,
                latency_ms=latency_ms,
                answer_status_match=ans_match,
                conflict_match=conf_match,
                escalation_match=esc_match,
                sensitivity_match=sens_match,
                taxonomy_valid=tax_ok,
                citation_provenance_valid=cited_ok,
            )
        )

    def _is_fully_correct(r: Agent2EvalCaseResult) -> bool:
        return (
            r.schema_valid
            and r.answer_status_match
            and r.conflict_match
            and r.escalation_match
            and r.sensitivity_match
            and r.taxonomy_valid
            and r.citation_provenance_valid
        )

    live_results = [r for r in results if not r.short_circuited]
    short_results = [r for r in results if r.short_circuited]

    total = len(cases) or 1
    live_denom = len(live_results) or 1
    live_successful = sum(1 for r in live_results if r.schema_valid)
    live_correct = sum(1 for r in live_results if _is_fully_correct(r))
    short_correct = sum(1 for r in short_results if _is_fully_correct(r))
    valid_but_incorrect = sum(
        1 for r in live_results if r.schema_valid and not _is_fully_correct(r)
    )

    return Agent2EvaluationReport(
        model=provider.model_name,
        prompt_version=provider.prompt_version,
        total_scenarios=len(cases),
        live_model_cases=len(live_results),
        short_circuited_cases=len(short_results),
        short_circuited_correct=short_correct,
        successful_responses=live_successful,
        failed_responses=len(live_results) - live_successful,
        provider_failures=provider_failures,
        invalid_outputs=invalid_outputs,
        valid_but_incorrect=valid_but_incorrect,
        total_retries=total_retries,
        provider_success_rate=(len(live_results) - provider_failures) / live_denom,
        schema_validity_rate=live_successful / live_denom,
        live_model_accuracy=live_correct / live_denom,
        end_to_end_correctness_rate=(live_correct + short_correct) / total,
        answerability_accuracy=sum(1 for r in live_results if r.answer_status_match) / live_denom,
        conflict_detection_accuracy=sum(1 for r in live_results if r.conflict_match) / live_denom,
        escalation_accuracy=sum(1 for r in live_results if r.escalation_match) / live_denom,
        sensitivity_accuracy=sum(1 for r in live_results if r.sensitivity_match) / live_denom,
        taxonomy_validity_rate=sum(1 for r in live_results if r.taxonomy_valid) / live_denom,
        citation_provenance_rate=sum(1 for r in live_results if r.citation_provenance_valid) / live_denom,
        avg_latency_ms=(sum(live_latencies) / len(live_latencies)) if live_latencies else 0.0,
        p95_latency_ms=_p95(live_latencies),
        case_results=results,
    )


def run_live_agent2_evaluation(
    cases: Sequence[Agent2EvalCaseSpec],
    *,
    model: str | None = None,
) -> Agent2EvaluationReport:
    """Explicitly invoked live Gemini evaluation entrypoint (never run in unit tests)."""
    provider = GeminiAgent2Provider(model=model)
    return evaluate_agent2_provider(provider, cases)
