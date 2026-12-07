"""Synthetic deterministic calibration fixtures; these are not benchmark evidence."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from switchboard.contracts import ModelTier, ResidencyRegime
from switchboard.planner.contracts import StepKind, WorkflowKind
from switchboard.router.contracts import RoutingContext
from switchboard.router.cost_model import (
    AdaptiveCostModel,
    CostPolicy,
    CostSelection,
    QualityCalibration,
    TimingCalibration,
    stage0_p1_timings,
)
from switchboard.router.features import (
    RoutingBudget,
    RoutingFeatures,
    StepComplexity,
    extract_routing_features,
)

S, L = ModelTier.SMALL, ModelTier.LARGE


def budget(**changes: Any) -> RoutingBudget:
    return RoutingBudget.model_validate(
        {
            "remaining_attempts": 6,
            "remaining_escalations": 2,
            "remaining_latency_ms": 60_000.0,
            **changes,
        }
    )


def features(**changes: Any) -> RoutingFeatures:
    return RoutingFeatures.model_validate(
        {
            "step_kind": StepKind.LLM_QA,
            "prompt_tokens": 128,
            "output_token_cap": 16,
            "evidence_count": 1,
            "schema_field_count": 3,
            "regime": ResidencyRegime.SINGLE_MODEL,
            "resident_tiers": (),
            "budget": budget(),
            **changes,
        }
    )


def quality(tier: ModelTier, **changes: Any) -> QualityCalibration:
    return QualityCalibration.model_validate(
        {
            "step_kind": StepKind.LLM_QA,
            "complexity": StepComplexity.SIMPLE,
            "tier": tier,
            "task_count": 100,
            "successes": 99,
            "eligible_failures": 1,
            "max_prompt_tokens": 1700,
            "max_output_tokens": 192,
            "max_evidence_count": 1,
            "max_schema_fields": 4,
            "development_source": "synthetic_unit_fixture_not_measurement",
            **changes,
        }
    )


def model(*cells: QualityCalibration, **changes: Any) -> AdaptiveCostModel:
    return AdaptiveCostModel(timings=stage0_p1_timings(), quality=cells, **changes)


def test_stage0_constants_match_preserved_evidence() -> None:
    path = Path(__file__).resolve().parents[2] / "bench/results/stage0_summary.json"
    # Git stores LF; Windows autocrlf materializes CRLF. Verify identical content
    # against the committed LF digest rather than the host's checkout encoding.
    assert hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == (
        "eeaf56131e8bb48401a3301c2854d71e340db1ad3b44be820cd7cefe02351cc6"
    )
    raw = json.loads(path.read_text())
    for t, tag in zip(stage0_p1_timings(), raw["models"], strict=True):
        m = raw["models"][tag]
        assert t.prefill_tokens_per_s == m["r2_median_prefill_tok_per_s"]
        assert t.decode_tokens_per_s == m["r2_median_decode_tok_per_s"]
        assert t.cold_load_ms == m["r1_median_load_ms"]
        assert t.warm_load_ms == m["r2_median_load_ms"]
    assert (
        stage0_p1_timings()[0].switch_load_ms
        == raw["r3_switching"]["large_to_small_median_load_ms"]
    )
    assert (
        stage0_p1_timings()[1].switch_load_ms
        == raw["r3_switching"]["small_to_large_median_load_ms"]
    )


def test_components_warm_cold_switch_and_unknown_without_double_counting() -> None:
    m = model()
    cold = m.estimate(features(), L).initial
    warm = m.estimate(features(resident_tiers=(L,)), L).initial
    switch = m.estimate(features(resident_tiers=(S,)), L).initial
    unknown = m.estimate(features(resident_tiers=None), L).initial
    assert cold and warm and switch and unknown
    assert cold.prefill_ms == pytest.approx(128 / 2708.29 * 1000)
    assert cold.decoding_ms == pytest.approx(16 / 52.94 * 1000)
    assert cold.loading_ms == 4498.45 and cold.switching_ms == 0
    assert warm.loading_ms == 19.56 and warm.resource_check_ms == 100
    assert switch.loading_ms == 4707.97 and switch.switching_ms == 42.9
    assert switch.resource_check_ms == 200
    assert switch == unknown
    coexistent = m.estimate(
        features(regime=ResidencyRegime.SIMULTANEOUS, resident_tiers=(S,)), L
    ).initial
    assert coexistent == cold


def test_quality_aware_selection_and_residency_can_change_cheapest_tier() -> None:
    assert model(quality(S, successes=50), quality(L)).select(features()).selected_tier == L
    m = model(quality(S), quality(L))
    assert m.select(features(resident_tiers=(L,))).selected_tier == L
    assert (
        m.select(features(regime=ResidencyRegime.SIMULTANEOUS, resident_tiers=(S, L))).selected_tier
        == S
    )
    assert m.select(features()).selected_tier == S


def test_uncertainty_rejects_tiny_perfect_samples_and_out_of_scope_cells() -> None:
    tiny = model(quality(S, task_count=4, successes=4, eligible_failures=0))
    e = tiny.estimate(features(), S)
    assert e.success.mean == 1.0 and e.success.lower < 0.8
    assert tiny.select(features()).selected_tier is None
    calibrated = model(quality(S))
    for f in (
        features(prompt_tokens=1750),
        features(evidence_count=2),
        features(schema_field_count=5),
        features(output_token_cap=256),
    ):
        assert calibrated.estimate(f, S).success.mean is None


def test_missing_calibration_is_unknown_not_zero_or_automatic_large() -> None:
    m = model()
    result = m.select(features(escalation_allowed=True))
    assert result.selected_tier is None
    for e in result.estimates:
        assert e.success.mean is None and e.success.lower == 0 and e.success.upper == 1
    small = result.estimates[0]
    assert small.initial and small.escalation
    assert small.expected_latency_ms == small.initial.total_ms + small.escalation.total_ms
    assert AdaptiveCostModel(timings=()).estimate(features(), L).expected_latency_ms is None
    assert (
        model(policy=CostPolicy(resource_check_ms=None)).estimate(features(), S).expected_latency_ms
        is None
    )


def test_escalation_probability_is_eligible_failure_not_all_failure() -> None:
    q = quality(S, successes=60, eligible_failures=30)
    m = model(q, quality(L), quality(L, after_small_failure=True, successes=90))
    e = m.estimate(features(escalation_allowed=True), S)
    assert e.initial and e.escalation
    assert e.success.mean == pytest.approx(0.60 + 0.30 * 0.90)
    assert e.expected_escalation_ms == pytest.approx(0.30 * e.escalation.total_ms)
    assert e.expected_latency_ms == pytest.approx(e.initial.total_ms + e.expected_escalation_ms)
    assert e.budget_latency_ms == e.initial.total_ms + e.escalation.total_ms
    # Unconditional LARGE accuracy cannot establish success on SMALL's failure subset.
    missing_conditional = model(q, quality(L)).estimate(features(escalation_allowed=True), S)
    assert missing_conditional.success.mean is None
    assert missing_conditional.success.lower == model(q).estimate(features(), S).success.lower
    # Non-eligible failures (including policy, missing evidence, infrastructure) get no retry cost.
    no_eligible = model(quality(S, successes=60, eligible_failures=0)).estimate(
        features(escalation_allowed=True), S
    )
    assert no_eligible.expected_escalation_ms == 0.0


@pytest.mark.parametrize(
    "change",
    [
        {"remaining_attempts": 1},
        {"remaining_escalations": 0},
        {"remaining_attempts": 2, "reserved_attempts": 1},
    ],
)
def test_escalation_respects_remaining_attempt_and_escalation_budgets(
    change: dict[str, int],
) -> None:
    e = model().estimate(features(escalation_allowed=True, budget=budget(**change)), S)
    assert not e.escalation_enabled and e.escalation is None


def test_budget_rejection_and_full_path_reserve() -> None:
    m = model(quality(S), quality(L))
    assert m.select(features(budget=budget(remaining_attempts=0))).selected_tier is None
    assert m.select(features(budget=budget(remaining_latency_ms=1.0))).selected_tier is None
    f = features(escalation_allowed=True)
    e = m.estimate(f, S)
    assert e.expected_latency_ms and e.budget_latency_ms
    assert e.budget_latency_ms > e.expected_latency_ms
    constrained = features(
        escalation_allowed=True, budget=budget(remaining_latency_ms=e.expected_latency_ms + 1.0)
    )
    assert not m.estimate(constrained, S).budget_eligible
    assert not m.estimate(features(budget=budget(reserved_latency_ms=60_000.0)), S).budget_eligible


def test_cost_monotonicity_and_fallback_residency() -> None:
    m = model()
    base = m.estimate(features(), S)
    assert base.expected_latency_ms is not None
    for f in (features(prompt_tokens=256), features(output_token_cap=32)):
        e = m.estimate(f, S)
        assert e.expected_latency_ms is not None
        assert e.expected_latency_ms > base.expected_latency_ms
    coexistent = m.estimate(
        features(
            regime=ResidencyRegime.SIMULTANEOUS,
            resident_tiers=(S, L),
            escalation_allowed=True,
        ),
        S,
    )
    single = m.estimate(features(resident_tiers=(S,), escalation_allowed=True), S)
    assert coexistent.escalation and single.escalation
    assert coexistent.escalation.loading_ms == 19.56
    assert single.escalation.loading_ms == 4707.97
    assert single.escalation.switching_ms == 42.9
    assert not m.estimate(features(escalation_allowed=True), L).escalation_enabled


def test_shared_extractor_discards_ids_and_unknown_size_is_conservative() -> None:
    def extract(run_id: str, step_id: str) -> RoutingFeatures:
        return extract_routing_features(
            RoutingContext(
                run_id=run_id,
                step_id=step_id,
                workflow_kind=WorkflowKind.W2,
                step_kind=StepKind.LLM_QA,
            ),
            output_token_cap=192,
            evidence_count=1,
            schema_field_count=3,
            regime=ResidencyRegime.SINGLE_MODEL,
            resident_tiers=None,
            budget=budget(),
        )

    f = extract("task-one", "answer")
    assert f == extract("different-family", "another-id")
    assert f.prompt_tokens == 2048 - 192 - 64 and f.prompt_size_assumed
    assert f.complexity == StepComplexity.SIMPLE
    assert features(step_kind=StepKind.LLM_SUMMARY).complexity == StepComplexity.COMPLEX
    result = model(quality(S), quality(L)).select(features())
    assert (
        result.model_dump_json()
        == model(quality(S), quality(L)).select(features()).model_dump_json()
    )
    assert CostSelection.model_validate_json(result.model_dump_json()) == result


def test_request_estimation_shares_step_costs_and_propagates_warm_residency() -> None:
    m = model(quality(S))
    f = features()
    r = m.estimate_request((f, f), S)
    assert r.steps[0] == m.estimate(f, S)
    assert r.steps[0].initial and r.steps[1].initial
    assert r.steps[0].initial.loading_ms == 1956.02
    assert r.steps[1].initial.loading_ms == 17.13
    assert r.success_lower == pytest.approx(max(0, 2 * r.steps[0].success.lower - 1))
    assert r.budget_eligible and r.quality_eligible
    f = features(budget=budget(remaining_attempts=1))
    assert not m.estimate_request((f, f), S).budget_eligible
    f = features(budget=budget(remaining_latency_ms=2300.0))
    assert not m.estimate_request((f, f), S).budget_eligible
    f = features(escalation_allowed=True)
    r = m.estimate_request((f, f), S)
    assert r.steps[1].initial and r.steps[1].initial.loading_ms == 2719.88
    with pytest.raises(ValueError):
        m.estimate_request((), S)
    with pytest.raises(ValueError):
        m.estimate_request((features(), features(resident_tiers=(L,))), S)


@pytest.mark.parametrize(
    "change",
    [
        {"prompt_tokens": True},
        {"prompt_tokens": "128"},
        {"prompt_tokens": 2048},
        {"prompt_tokens": 0},
        {"output_token_cap": 257},
        {"evidence_count": -1},
        {"schema_field_count": 65},
        {"resident_tiers": (S, L)},
        {"resident_tiers": (S, S)},
        {"step_kind": StepKind.CALCULATOR},
        {"expected_answer": "30"},
        {"benchmark_label": "easy"},
    ],
)
def test_invalid_or_leaking_features_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        features(**change)


def test_invalid_calibration_and_budget_rejected() -> None:
    for change in (
        {"remaining_latency_ms": float("nan")},
        {"remaining_attempts": True},
        {"remaining_latency_ms": float("inf")},
        {"remaining_escalations": -1},
    ):
        with pytest.raises(ValidationError):
            budget(**change)
    for change in (
        {"successes": 101},
        {"task_count": 0},
        {"eligible_failures": 2},
        {"tier": S, "after_small_failure": True},
    ):
        with pytest.raises(ValidationError):
            quality(S, **change) if "tier" not in change else QualityCalibration.model_validate(
                {**quality(S).model_dump(), **change}
            )
    for rate in (0, -1, 1e-300, float("nan"), float("inf"), True):
        with pytest.raises(ValidationError):
            TimingCalibration.model_validate(
                {
                    **stage0_p1_timings()[0].model_dump(),
                    "decode_tokens_per_s": rate,
                }
            )
    with pytest.raises(ValueError, match="duplicate timing"):
        AdaptiveCostModel(timings=(stage0_p1_timings()[0],) * 2)
    with pytest.raises(ValueError, match="duplicate quality"):
        model(quality(S), quality(S))
    wrong_digest = TimingCalibration.model_validate(
        {
            **stage0_p1_timings()[0].model_dump(),
            "model_digest": "0" * 64,
        }
    )
    with pytest.raises(ValueError, match="digest"):
        AdaptiveCostModel(timings=(wrong_digest,))
