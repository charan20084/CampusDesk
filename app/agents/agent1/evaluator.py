from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
from typing import Sequence

from app.agents.agent1.provider import (
    Agent1InvalidResponseError,
    Agent1Provider,
    Agent1ProviderError,
    GeminiAgent1Provider,
)
from app.agents.agent1.schemas import Agent1Input, Agent1NormalizedOutput


@dataclass(frozen=True)
class EvalCaseSpec:
    scenario_id: str
    agent1_input: Agent1Input
    expected_primary_request_type: str
    expected_is_sensitive: bool
    expected_multiple_requests: bool
    expected_needs_clarification: bool
    expected_category_code: str | None


@dataclass(frozen=True)
class EvalCaseResult:
    scenario_id: str
    structured_valid: bool
    taxonomy_valid: bool
    api_failed: bool
    retries: int
    latency_ms: float
    primary_match: bool
    sensitive_expected: bool
    sensitive_predicted: bool
    multiple_expected: bool
    multiple_predicted: bool
    clarification_match: bool
    category_expected: str | None
    category_predicted: str | None
    category_match: bool
    error_category: str | None = None


@dataclass(frozen=True)
class Agent1EvaluationReport:
    model: str
    prompt_version: str
    total_scenarios: int
    successful_responses: int
    malformed_or_invalid_responses: int
    api_failures: int
    total_retries: int
    structured_output_validity_rate: float
    taxonomy_membership_validity_rate: float
    primary_request_type_accuracy: float
    sensitive_grievance_recall: float
    multiple_request_precision: float
    multiple_request_recall: float
    clarification_accuracy: float
    category_accuracy: float
    avg_latency_ms: float
    p95_latency_ms: float
    case_results: list[EvalCaseResult] = field(default_factory=list)


def _p95(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[idx]


def evaluate_agent1_provider(
    provider: Agent1Provider,
    cases: Sequence[EvalCaseSpec],
) -> Agent1EvaluationReport:
    """Run deterministic evaluation of an Agent1Provider against labeled scenarios."""
    results: list[EvalCaseResult] = []
    for case in cases:
        t0 = time.perf_counter()
        retries = 0
        output: Agent1NormalizedOutput | None = None
        err_cat: str | None = None
        api_failed = False
        structured_valid = False
        taxonomy_valid = False

        try:
            if hasattr(provider, "analyze_with_stats"):
                output, stats = provider.analyze_with_stats(case.agent1_input)  # type: ignore[attr-defined]
                latency_ms = stats.latency_ms
                retries = stats.retries
            else:
                output = provider.analyze(case.agent1_input)
                latency_ms = (time.perf_counter() - t0) * 1000.0
            structured_valid = True
            taxonomy_valid = True
        except Agent1InvalidResponseError as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            err_cat = type(exc).__name__
        except Agent1ProviderError as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            api_failed = True
            err_cat = type(exc).__name__

        if output is not None:
            results.append(
                EvalCaseResult(
                    scenario_id=case.scenario_id,
                    structured_valid=structured_valid,
                    taxonomy_valid=taxonomy_valid,
                    api_failed=api_failed,
                    retries=retries,
                    latency_ms=latency_ms,
                    primary_match=(output.primary_request_type == case.expected_primary_request_type),
                    sensitive_expected=case.expected_is_sensitive,
                    sensitive_predicted=output.is_sensitive,
                    multiple_expected=case.expected_multiple_requests,
                    multiple_predicted=output.multiple_requests_detected,
                    clarification_match=(output.needs_clarification == case.expected_needs_clarification),
                    category_expected=case.expected_category_code,
                    category_predicted=output.recommended_category_code,
                    category_match=(output.recommended_category_code == case.expected_category_code),
                )
            )
        else:
            results.append(
                EvalCaseResult(
                    scenario_id=case.scenario_id,
                    structured_valid=False,
                    taxonomy_valid=False,
                    api_failed=api_failed,
                    retries=retries,
                    latency_ms=latency_ms,
                    primary_match=False,
                    sensitive_expected=case.expected_is_sensitive,
                    sensitive_predicted=False,
                    multiple_expected=case.expected_multiple_requests,
                    multiple_predicted=False,
                    clarification_match=False,
                    category_expected=case.expected_category_code,
                    category_predicted=None,
                    category_match=False,
                    error_category=err_cat,
                )
            )

    total = len(results)
    succ = sum(1 for r in results if r.structured_valid)
    malformed = sum(1 for r in results if not r.structured_valid and not r.api_failed)
    api_fails = sum(1 for r in results if r.api_failed)
    total_retries = sum(r.retries for r in results)

    sens_expected = [r for r in results if r.sensitive_expected]
    sens_tp = sum(1 for r in sens_expected if r.sensitive_predicted)
    sens_recall = (sens_tp / len(sens_expected)) if sens_expected else 1.0

    mult_expected = [r for r in results if r.multiple_expected]
    mult_pred = [r for r in results if r.multiple_predicted]
    mult_tp = sum(1 for r in results if r.multiple_expected and r.multiple_predicted)
    mult_prec = (mult_tp / len(mult_pred)) if mult_pred else (1.0 if not mult_expected else 0.0)
    mult_rec = (mult_tp / len(mult_expected)) if mult_expected else 1.0

    latencies = [r.latency_ms for r in results]
    return Agent1EvaluationReport(
        model=provider.model_name,
        prompt_version=provider.prompt_version,
        total_scenarios=total,
        successful_responses=succ,
        malformed_or_invalid_responses=malformed,
        api_failures=api_fails,
        total_retries=total_retries,
        structured_output_validity_rate=(succ / total) if total else 0.0,
        taxonomy_membership_validity_rate=(sum(1 for r in results if r.taxonomy_valid) / total) if total else 0.0,
        primary_request_type_accuracy=(sum(1 for r in results if r.primary_match) / total) if total else 0.0,
        sensitive_grievance_recall=sens_recall,
        multiple_request_precision=mult_prec,
        multiple_request_recall=mult_rec,
        clarification_accuracy=(sum(1 for r in results if r.clarification_match) / total) if total else 0.0,
        category_accuracy=(sum(1 for r in results if r.category_match) / total) if total else 0.0,
        avg_latency_ms=(sum(latencies) / total) if total else 0.0,
        p95_latency_ms=_p95(latencies),
        case_results=results,
    )


def compare_gemini_models(
    models: Sequence[str],
    cases: Sequence[EvalCaseSpec],
    *,
    timeout_seconds: float | None = None,
    max_retries: int | None = None,
) -> list[Agent1EvaluationReport]:
    """Benchmark multiple configurable Gemini model identifiers on identical scenarios."""
    reports: list[Agent1EvaluationReport] = []
    for model_id in models:
        provider = GeminiAgent1Provider(
            model=model_id,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )
        reports.append(evaluate_agent1_provider(provider, cases))
    return reports
