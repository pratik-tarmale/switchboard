"""Stage 4E regression tests: recovery policies, uncertainty separation, and E/F fairness."""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path

import pytest

from switchboard.cli import _MOCK_DEV_RESPONSES, main
from switchboard.config import (
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import ModelTier, TaskTerminalOutcome
from switchboard.executors import DeterministicBM25Retriever, build_dev_corpus
from switchboard.executors.mock import MockExecutor, MockResponseSpec
from switchboard.planner import StepKind, WorkflowKind
from switchboard.router import (
    AdaptiveCostModel,
    AdaptiveRequestRouter,
    AdaptiveStepRouter,
    CostPolicy,
    RecoveryPolicyMode,
    RoutingBudget,
    RoutingContext,
    extract_step_routing_features,
    load_quality_calibrations,
    stage0_p1_timings,
)
from switchboard.runtime.pipeline import execute_workflow

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STAGE4D_CAL_PATH = (
    _REPO_ROOT / "bench" / "results" / "stage4d_dev_calibration_20261207T090924Z.json"
)


def _step_ctx(
    workflow: WorkflowKind,
    step_id: str,
    step_kind: StepKind,
    *,
    prompt_tokens: int = 825,
    residents: tuple[ModelTier, ...] | None = (),
    budget: RoutingBudget | None = None,
) -> RoutingContext:
    cfg = build_p1b_simultaneous_residency_config()
    return RoutingContext(
        run_id="test-stage4e",
        workflow_kind=workflow,
        step_id=step_id,
        step_kind=step_kind,
        attempt_number=1,
        regime=cfg.residency_regime,
        prompt_token_estimate=prompt_tokens,
        output_token_cap=192,
        evidence_count=2,
        resident_tiers=residents,
        residency_observed=True,
        budget=budget
        or RoutingBudget(
            remaining_attempts=6,
            remaining_escalations=3,
            remaining_latency_ms=120_000.0,
        ),
    )


def _grounded_mock_executor() -> MockExecutor:
    specs = {
        "extract_thresholds": MockResponseSpec(
            output_text=json.dumps(
                {
                    "citations": ["w1_attendance_policy_v1#w1_att_p1"],
                    "extracted_parameters": {
                        "base_fee_usd": "25.00",
                        "per_lab_fee_usd": "15.00",
                        "cap_usd": "100.00",
                        "missed_labs": "2",
                    },
                }
            )
        ),
        "draft_letter": MockResponseSpec(
            output_text=json.dumps(
                {
                    "citations": ["w1_attendance_policy_v1#w1_att_p1"],
                    "final_amount": "55.00",
                    "letter_text": (
                        "Under policy, the approved medical condonation fee for 2 missed "
                        "laboratories is 55.00 USD (25.00 USD base plus 15.00 USD per module, "
                        "capped at 100.00 USD)."
                    ),
                }
            )
        ),
        **_MOCK_DEV_RESPONSES,
    }
    return MockExecutor(step_specs=specs)


def test_strict_wilson_comparator_preserved_on_stage4d_calibration() -> None:
    calibrations = load_quality_calibrations(_STAGE4D_CAL_PATH)
    default_policy = CostPolicy()
    assert default_policy.recovery_mode == RecoveryPolicyMode.STRICT_WILSON_ABSTAIN

    model = AdaptiveCostModel(timings=stage0_p1_timings(), quality=calibrations)
    cfg = build_p1b_simultaneous_residency_config()
    step_router = AdaptiveStepRouter(cost_model=model)
    req_router = AdaptiveRequestRouter(cost_model=model)

    w1_s1 = step_router.evaluate_step(
        _step_ctx(WorkflowKind.W1, "extract_thresholds", StepKind.LLM_EXTRACT), cfg
    )
    assert w1_s1.decision is not None
    assert w1_s1.decision.selected_tier == ModelTier.LARGE
    assert w1_s1.cost_selection.used_fallback is False

    w1_s2 = step_router.evaluate_step(
        _step_ctx(WorkflowKind.W1, "draft_letter", StepKind.LLM_DRAFT), cfg
    )
    assert w1_s2.decision is None
    assert w1_s2.halt_outcome == TaskTerminalOutcome.ABSTAIN

    w2_req = req_router.evaluate_request(
        (
            _step_ctx(WorkflowKind.W2, "answer_with_citations", StepKind.LLM_QA, prompt_tokens=714),
            _step_ctx(
                WorkflowKind.W2, "structured_summary", StepKind.LLM_SUMMARY, prompt_tokens=950
            ),
        ),
        cfg,
    )
    assert w2_req.decision is None
    assert w2_req.halt_outcome == TaskTerminalOutcome.ABSTAIN


@pytest.mark.parametrize("penalty_z", [1.0, 0.0])
def test_beta_penalized_without_fallback_still_abstains_on_w1_draft_and_f(
    penalty_z: float,
) -> None:
    calibrations = load_quality_calibrations(_STAGE4D_CAL_PATH)
    model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=calibrations,
        policy=CostPolicy(
            recovery_mode=RecoveryPolicyMode.BETA_PENALIZED_ABSTAIN,
            beta_penalty_z=penalty_z,
        ),
    )
    cfg = build_p1b_simultaneous_residency_config()
    step_router = AdaptiveStepRouter(cost_model=model)
    req_router = AdaptiveRequestRouter(cost_model=model)

    w1_s2 = step_router.evaluate_step(
        _step_ctx(WorkflowKind.W1, "draft_letter", StepKind.LLM_DRAFT), cfg
    )
    assert w1_s2.decision is None
    assert w1_s2.halt_outcome == TaskTerminalOutcome.ABSTAIN

    for wf, c1, c2 in (
        (
            WorkflowKind.W1,
            _step_ctx(WorkflowKind.W1, "extract_thresholds", StepKind.LLM_EXTRACT),
            _step_ctx(WorkflowKind.W1, "draft_letter", StepKind.LLM_DRAFT, prompt_tokens=1081),
        ),
        (
            WorkflowKind.W2,
            _step_ctx(WorkflowKind.W2, "answer_with_citations", StepKind.LLM_QA, prompt_tokens=714),
            _step_ctx(
                WorkflowKind.W2, "structured_summary", StepKind.LLM_SUMMARY, prompt_tokens=970
            ),
        ),
    ):
        req_eval = req_router.evaluate_request((c1, c2), cfg)
        assert req_eval.decision is None, f"expected abstention for {wf} with F without fallback"
        assert req_eval.halt_outcome == TaskTerminalOutcome.ABSTAIN


def test_strict_or_large_fallback_recovers_coverage_preserving_ci_transparency() -> None:
    calibrations = load_quality_calibrations(_STAGE4D_CAL_PATH)
    model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=calibrations,
        policy=CostPolicy(recovery_mode=RecoveryPolicyMode.STRICT_OR_LARGE_FALLBACK),
    )
    cfg = build_p1a_single_residency_config()
    step_router = AdaptiveStepRouter(cost_model=model)
    req_router = AdaptiveRequestRouter(cost_model=model)

    w1_s1 = step_router.evaluate_step(
        _step_ctx(WorkflowKind.W1, "extract_thresholds", StepKind.LLM_EXTRACT), cfg
    )
    assert w1_s1.decision is not None
    assert w1_s1.decision.selected_tier == ModelTier.LARGE
    assert w1_s1.decision.rule_id == "strategy_e_cost_large"
    assert w1_s1.cost_selection.used_fallback is False

    w1_s2 = step_router.evaluate_step(
        _step_ctx(WorkflowKind.W1, "draft_letter", StepKind.LLM_DRAFT), cfg
    )
    assert w1_s2.decision is not None
    assert w1_s2.decision.selected_tier == ModelTier.LARGE
    assert w1_s2.decision.rule_id == "strategy_e_recovery_fallback_large"
    assert w1_s2.cost_selection.used_fallback is True
    large_est = next(e for e in w1_s2.cost_selection.estimates if e.tier == ModelTier.LARGE)
    assert large_est.success.lower < 0.80  # Empirical Wilson CI stays unmanipulated.

    w2_req = req_router.evaluate_request(
        (
            _step_ctx(WorkflowKind.W2, "answer_with_citations", StepKind.LLM_QA, prompt_tokens=714),
            _step_ctx(
                WorkflowKind.W2, "structured_summary", StepKind.LLM_SUMMARY, prompt_tokens=950
            ),
        ),
        cfg,
    )
    assert w2_req.decision is not None
    assert w2_req.selected_tier == ModelTier.LARGE
    assert w2_req.decision.rule_id == "strategy_f_recovery_fallback_large"
    assert w2_req.cost_selection.used_fallback is True


def test_beta_or_large_fallback_specializes_e_and_shares_policy_with_f() -> None:
    calibrations = load_quality_calibrations(_STAGE4D_CAL_PATH)
    model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=calibrations,
        policy=CostPolicy(
            recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
            beta_penalty_z=0.0,
        ),
    )
    cfg = build_p1b_simultaneous_residency_config()
    e_router = AdaptiveStepRouter(cost_model=model, allow_escalation=True)
    e_noesc_router = AdaptiveStepRouter(cost_model=model, max_escalations=0, allow_escalation=False)
    f_router = AdaptiveRequestRouter(cost_model=model)

    # E chooses SMALL+esc on extract, LARGE fallback on draft, LARGE on qa, SMALL on summary.
    e_extract = e_router.evaluate_step(
        _step_ctx(WorkflowKind.W1, "extract_thresholds", StepKind.LLM_EXTRACT), cfg
    )
    e_noesc_extract = e_noesc_router.evaluate_step(
        _step_ctx(WorkflowKind.W1, "extract_thresholds", StepKind.LLM_EXTRACT), cfg
    )
    assert e_extract.decision is not None and e_extract.decision.selected_tier == ModelTier.SMALL
    assert e_extract.cost_selection.used_fallback is False
    assert (
        e_noesc_extract.decision is not None
        and e_noesc_extract.decision.selected_tier == ModelTier.LARGE
    )

    e_qa = e_router.evaluate_step(
        _step_ctx(WorkflowKind.W2, "answer_with_citations", StepKind.LLM_QA, prompt_tokens=714), cfg
    )
    assert e_qa.decision is not None and e_qa.decision.selected_tier == ModelTier.LARGE

    e_summary = e_router.evaluate_step(
        _step_ctx(WorkflowKind.W2, "structured_summary", StepKind.LLM_SUMMARY, prompt_tokens=950),
        cfg,
    )
    assert e_summary.decision is not None and e_summary.decision.selected_tier == ModelTier.SMALL
    assert e_summary.cost_selection.used_fallback is False

    # F falls back conservatively to LARGE even when causal step-2 bound (970) exceeds
    # LARGE's observed dev max (959) while staying inside SMALL's calibrated range (<= 974).
    f_w2 = f_router.evaluate_request(
        (
            _step_ctx(WorkflowKind.W2, "answer_with_citations", StepKind.LLM_QA, prompt_tokens=714),
            _step_ctx(
                WorkflowKind.W2, "structured_summary", StepKind.LLM_SUMMARY, prompt_tokens=970
            ),
        ),
        cfg,
    )
    assert f_w2.decision is not None
    assert f_w2.selected_tier == ModelTier.LARGE
    assert f_w2.cost_selection.used_fallback is True


def test_recovery_preserves_uncalibrated_abstention_budget_halt_refuse_and_validators() -> None:
    cfg = build_p1b_simultaneous_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    calibrations = load_quality_calibrations(_STAGE4D_CAL_PATH)

    # 1. Missing calibration still abstains cleanly under fallback modes.
    uncal_model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=(),
        policy=CostPolicy(
            recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
            beta_penalty_z=0.0,
        ),
    )
    uncal_eval = AdaptiveStepRouter(cost_model=uncal_model).evaluate_step(
        _step_ctx(WorkflowKind.W1, "extract_thresholds", StepKind.LLM_EXTRACT), cfg
    )
    assert uncal_eval.decision is None
    assert uncal_eval.halt_outcome == TaskTerminalOutcome.ABSTAIN

    # 2. Insufficient latency budget halts LARGE fallback as FAILED (never silently executes).
    cal_model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=calibrations,
        policy=CostPolicy(recovery_mode=RecoveryPolicyMode.STRICT_OR_LARGE_FALLBACK),
    )
    tight_budget = RoutingBudget(
        remaining_attempts=2,
        remaining_escalations=0,
        remaining_latency_ms=500.0,
    )
    tight_eval = AdaptiveStepRouter(cost_model=cal_model).evaluate_step(
        _step_ctx(WorkflowKind.W1, "draft_letter", StepKind.LLM_DRAFT, budget=tight_budget),
        cfg,
    )
    assert tight_eval.decision is None
    assert tight_eval.halt_outcome == TaskTerminalOutcome.FAILED

    # Check feature extraction boundary invariant remains pure.
    feats = extract_step_routing_features(
        _step_ctx(WorkflowKind.W1, "draft_letter", StepKind.LLM_DRAFT, budget=tight_budget),
        default_regime=cfg.residency_regime,
    )
    assert feats.budget.remaining_latency_ms == 500.0

    # 3. Safety gates: PolicyGate REFUSE, empty retrieval ABSTAIN, strict validator reject.
    policy_refuse_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-refuse",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=_grounded_mock_executor(),
        retriever=retriever,
        routing_strategy="E",
        router=AdaptiveStepRouter(cost_model=cal_model),
        policy_allowed=False,
        refusal_reason="Denied by PolicyGate",
    )
    assert policy_refuse_state.terminal_outcome == TaskTerminalOutcome.REFUSE

    empty_ret_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="e-empty-ret",
        query="zzzzunmatchedquantumxyz123",
        config=cfg,
        llm_executor=_grounded_mock_executor(),
        retriever=retriever,
        routing_strategy="E",
        router=AdaptiveStepRouter(cost_model=cal_model),
    )
    assert empty_ret_state.terminal_outcome == TaskTerminalOutcome.ABSTAIN

    tampered_executor = MockExecutor(
        step_specs={
            "extract_thresholds": _MOCK_DEV_RESPONSES["extract_thresholds"],
            "draft_letter": MockResponseSpec(
                output_text=json.dumps(
                    {
                        "citations": ["w1_attendance_policy_v1#w1_att_p1"],
                        "final_amount": "999.00",
                        "letter_text": "Incorrectly computed fee 999.00 USD.",
                    }
                )
            ),
        }
    )
    bad_val_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-tamper-fail",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=tampered_executor,
        retriever=retriever,
        routing_strategy="F",
        router=AdaptiveRequestRouter(cost_model=cal_model),
        top_k=2,
        expected_amount="55.00",
    )
    assert bad_val_state.terminal_outcome == TaskTerminalOutcome.FAILED


def test_cli_recovery_policy_wires_e_and_f_identically() -> None:
    out_e = StringIO()
    code_e = main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "E",
            "--calibration-json",
            str(_STAGE4D_CAL_PATH),
            "--recovery-policy",
            "beta_or_large_fallback",
            "--beta-penalty-z",
            "0.0",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--mock",
        ],
        executor_override=_grounded_mock_executor(),
        stdout=out_e,
    )
    assert code_e == 0
    summary_e = json.loads(out_e.getvalue())
    assert summary_e["terminal_outcome"] == "ANSWER", summary_e

    out_f = StringIO()
    code_f = main(
        [
            "run",
            "--workflow",
            "W2",
            "--query",
            "undergraduate borrowing limit days renewals",
            "--strategy",
            "F",
            "--calibration-json",
            str(_STAGE4D_CAL_PATH),
            "--recovery-policy",
            "strict_or_large_fallback",
            "--top-k",
            "2",
            "--mock",
        ],
        executor_override=_grounded_mock_executor(),
        stdout=out_f,
    )
    assert code_f == 0
    summary_f = json.loads(out_f.getvalue())
    assert summary_f["terminal_outcome"] == "ANSWER", summary_f

    # Out-of-scope evidence_count (top_k=3 > calibrated max_evidence_count=2) still abstains.
    out_oob = StringIO()
    code_oob = main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "E",
            "--calibration-json",
            str(_STAGE4D_CAL_PATH),
            "--recovery-policy",
            "beta_or_large_fallback",
            "--beta-penalty-z",
            "0.0",
            "--top-k",
            "3",
            "--mock",
        ],
        executor_override=_grounded_mock_executor(),
        stdout=out_oob,
    )
    assert code_oob == 0
    assert json.loads(out_oob.getvalue())["terminal_outcome"] == "ABSTAIN"

    with pytest.raises(SystemExit):
        main(
            [
                "run",
                "--workflow",
                "W1",
                "--query",
                "q",
                "--strategy",
                "B",
                "--recovery-policy",
                "strict_or_large_fallback",
                "--mock",
            ]
        )


def test_stage4e_aggregate_recomputation_tracks_diversity_and_fallbacks() -> None:
    from bench.runner.run_stage4e_experiments import compute_stage4e_aggregates

    sample = [
        {
            "policy_label": "beta_or_large_fallback_z0",
            "regime": "P1-B",
            "strategy_label": "E",
            "terminal_outcome": "ANSWER",
            "task_correct": True,
            "total_wall_ms": 2200.0,
            "predicted_expected_ms": 3000.0,
            "total_prompt_eval_tokens": 700,
            "total_eval_tokens": 120,
            "total_escalations": 0,
            "total_attempts": 4,
            "eviction_count": 0,
            "cold_load_count": 1,
            "total_routing_wall_ms": 1.2,
            "total_resource_guard_ms": 50.0,
            "total_eviction_ms": 0.0,
            "routing_decisions": [
                {"selected_tier": "large", "rule_id": "strategy_e_cost_large"},
                {"selected_tier": "small", "rule_id": "strategy_e_cost_small"},
            ],
        },
        {
            "policy_label": "strict_or_large_fallback",
            "regime": "P1-A",
            "strategy_label": "F",
            "terminal_outcome": "FAILED",
            "task_correct": False,
            "total_wall_ms": 3100.0,
            "predicted_expected_ms": 9000.0,
            "total_prompt_eval_tokens": 700,
            "total_eval_tokens": 80,
            "total_escalations": 0,
            "total_attempts": 4,
            "eviction_count": 0,
            "cold_load_count": 1,
            "total_routing_wall_ms": 0.8,
            "total_resource_guard_ms": 40.0,
            "total_eviction_ms": 0.0,
            "routing_decisions": [
                {"selected_tier": "large", "rule_id": "strategy_f_recovery_fallback_large"},
            ],
        },
    ]
    agg = compute_stage4e_aggregates(sample)
    assert agg["beta_or_large_fallback_z0:P1-B:E"]["routing_diversity_present"] is True
    assert agg["beta_or_large_fallback_z0:P1-B:E"]["coverage"] == 1.0
    assert agg["strict_or_large_fallback:P1-A:F"]["routing_diversity_present"] is False
    assert agg["strict_or_large_fallback:P1-A:F"]["fallback_decisions"] == 1
    assert agg["strict_or_large_fallback:P1-A:F"]["accuracy"] == 0.0
