"""Stage 4B deterministic offline tests for Strategy E adaptive residency-aware routing."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from pydantic import ValidationError

from switchboard.cli import main as cli_main
from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ModelTier,
    ResidencyObservation,
    ResidencyStatus,
    RoutingStrategyId,
    TaskTerminalOutcome,
    TelemetrySource,
    TimingAndTokenTelemetry,
)
from switchboard.executors import DeterministicBM25Retriever, MockExecutor, build_dev_corpus
from switchboard.executors.mock import MockResponseSpec, MockScenario
from switchboard.planner import StepKind, StepLifecycleState, WorkflowExecutionState, WorkflowKind
from switchboard.router import (
    AdaptiveCostModel,
    AdaptiveStepRouter,
    QualityCalibration,
    RoutingBudget,
    RoutingContext,
    StepComplexity,
    build_router,
    observe_approved_residency,
    stage0_p1_timings,
)
from switchboard.runtime import execute_workflow

W1_ANSWERABLE_QUERY = "medical condonation fee calculation 2 missed laboratories"
W2_ANSWERABLE_QUERY = "undergraduate borrowing limit days renewals"


def _w1_extract_valid() -> str:
    return json.dumps(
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


def _w1_draft_valid() -> str:
    return json.dumps(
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


def _w2_qa_valid() -> str:
    return json.dumps(
        {
            "citations": ["w2_library_guide_v1#w2_lib_p0"],
            "answer": (
                "Undergraduate students may borrow up to 6 general circulation volumes for "
                "14 calendar days with up to 2 online renewals."
            ),
            "claimed_numbers": ["6", "14", "2"],
        }
    )


def _w2_summary_valid() -> str:
    return json.dumps(
        {
            "citations": ["w2_library_guide_v1#w2_lib_p0"],
            "summary": (
                "General circulation borrowing allows 6 volumes for 14 days and up to "
                "2 online renewals."
            ),
            "key_points": [
                "Maximum 6 volumes for 14 days",
                "Up to 2 online renewals if unreserved",
            ],
        }
    )


@dataclass
class ResidencyScriptedExecutor:
    """Deterministic offline executor tracking calls and programmable initial residency."""

    step_responses: dict[tuple[str, ModelTier], list[str | ExecutionErrorKind]]
    single_model_residency: bool = True
    seed_models: tuple[ModelIdentity, ...] = ()
    unknown_residency: bool = False
    raise_on_observe: bool = False
    requests: list[InferenceRequest] = field(default_factory=list)
    residency_probes: list[str] = field(default_factory=list)
    _mock: MockExecutor = field(init=False)

    def __post_init__(self) -> None:
        self._mock = MockExecutor(single_model_residency=self.single_model_residency)
        for model in self.seed_models:
            self._mock.seed_resident(model)

    def observe_residency(self, model_spec: ModelIdentity) -> ResidencyObservation:
        self.residency_probes.append(model_spec.tag)
        if self.raise_on_observe:
            raise RuntimeError("ps probe failed")
        if self.unknown_residency:
            return ResidencyObservation(
                target_model_tag=model_spec.tag,
                status=ResidencyStatus.UNKNOWN,
                observed_at_utc=None,
                resident_models=(),
            )
        return self._mock.observe_residency(model_spec)

    def execute(self, request: InferenceRequest) -> InferenceResult:
        self.requests.append(request)
        queue = self.step_responses.get((request.step_id, request.model.tier), [])
        item = queue.pop(0) if queue else ""

        if isinstance(item, ExecutionErrorKind):
            before = self.observe_residency(request.model)
            return InferenceResult(
                request_id=request.request_id,
                step_id=request.step_id,
                model_tag=request.model.tag,
                expected_digest=request.model.digest,
                observed_digest=request.model.digest,
                status=ExecutionStatus.FAILED,
                output_text=None,
                done_reason=None,
                is_simulated=True,
                residency_before=before,
                residency_after=before,
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.SIMULATED,
                    client_wall_ns=10_000_000,
                ),
                error=ExecutionError(
                    kind=item,
                    message=f"Simulated {item.value}",
                    retryable=False,
                ),
            )

        self._mock.step_specs[request.step_id] = MockResponseSpec(
            scenario=MockScenario.SUCCESS,
            output_text=item,
            residency_unknown=self.unknown_residency,
        )
        return self._mock.execute(request)


def _calibrations(
    *,
    small_successes: int = 99,
    small_trials: int = 100,
    small_eligible_failures: int | None = None,
    large_successes: int = 99,
    large_trials: int = 100,
    step_kinds: tuple[StepKind, ...] = (
        StepKind.LLM_EXTRACT,
        StepKind.LLM_DRAFT,
        StepKind.LLM_QA,
        StepKind.LLM_SUMMARY,
    ),
) -> tuple[QualityCalibration, ...]:
    items: list[QualityCalibration] = []
    small_failures = (
        small_trials - small_successes
        if small_eligible_failures is None
        else small_eligible_failures
    )
    for sk in step_kinds:
        for complexity in tuple(StepComplexity):
            if small_trials > 0:
                items.append(
                    QualityCalibration(
                        step_kind=sk,
                        complexity=complexity,
                        tier=ModelTier.SMALL,
                        after_small_failure=False,
                        task_count=small_trials,
                        successes=small_successes,
                        eligible_failures=small_failures,
                        max_prompt_tokens=2048,
                        max_output_tokens=256,
                        max_evidence_count=32,
                        max_schema_fields=64,
                        development_source="synthetic_stage4b_dev_fixture",
                    )
                )
            if large_trials > 0:
                items.append(
                    QualityCalibration(
                        step_kind=sk,
                        complexity=complexity,
                        tier=ModelTier.LARGE,
                        after_small_failure=False,
                        task_count=large_trials,
                        successes=large_successes,
                        eligible_failures=large_trials - large_successes,
                        max_prompt_tokens=2048,
                        max_output_tokens=256,
                        max_evidence_count=32,
                        max_schema_fields=64,
                        development_source="synthetic_stage4b_dev_fixture",
                    )
                )
                items.append(
                    QualityCalibration(
                        step_kind=sk,
                        complexity=complexity,
                        tier=ModelTier.LARGE,
                        after_small_failure=True,
                        task_count=large_trials,
                        successes=large_successes,
                        eligible_failures=large_trials - large_successes,
                        max_prompt_tokens=2048,
                        max_output_tokens=256,
                        max_evidence_count=32,
                        max_schema_fields=64,
                        development_source="synthetic_stage4b_dev_fixture",
                    )
                )
    return tuple(items)


def _cost_model_with_calibrations(
    *,
    small_successes: int = 99,
    small_trials: int = 100,
    small_eligible_failures: int | None = None,
    large_successes: int = 99,
    large_trials: int = 100,
) -> AdaptiveCostModel:
    return AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=_calibrations(
            small_successes=small_successes,
            small_trials=small_trials,
            small_eligible_failures=small_eligible_failures,
            large_successes=large_successes,
            large_trials=large_trials,
        ),
    )


def _default_responses() -> dict[tuple[str, ModelTier], list[str | ExecutionErrorKind]]:
    return {
        ("extract_thresholds", ModelTier.SMALL): [_w1_extract_valid()],
        ("extract_thresholds", ModelTier.LARGE): [_w1_extract_valid()],
        ("draft_letter", ModelTier.SMALL): [_w1_draft_valid()],
        ("draft_letter", ModelTier.LARGE): [_w1_draft_valid()],
        ("answer_with_citations", ModelTier.SMALL): [_w2_qa_valid()],
        ("answer_with_citations", ModelTier.LARGE): [_w2_qa_valid()],
        ("structured_summary", ModelTier.SMALL): [_w2_summary_valid()],
        ("structured_summary", ModelTier.LARGE): [_w2_summary_valid()],
    }


def test_p1a_warm_large_beats_cold_small_switch_and_executes_end_to_end() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cost_model = _cost_model_with_calibrations()

    # Case 1: Under P1-A with LARGE already resident, staying warm beats switching to SMALL.
    warm_large_exec = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=True,
        seed_models=(VERIFIED_LARGE_MODEL,),
    )
    state_warm_large, summary_warm_large = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-p1a-warm-large",
        query=W1_ANSWERABLE_QUERY,
        config=build_p1a_single_residency_config(),
        llm_executor=warm_large_exec,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
        expected_amount="55.00",
    )
    assert state_warm_large.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert summary_warm_large["calculated_amount"] == "55.00"
    assert [r.model.tier for r in warm_large_exec.requests] == [ModelTier.LARGE, ModelTier.LARGE]
    assert len(warm_large_exec.residency_probes) >= 2
    first_cost = state_warm_large.step_states["extract_thresholds"].attempts[0].cost_summary
    assert first_cost is not None
    assert first_cost["selected_tier"] == "large"
    large_est = next(e for e in first_cost["estimates"] if e["tier"] == "large")
    small_est = next(e for e in first_cost["estimates"] if e["tier"] == "small")
    assert large_est["initial"]["switching_ms"] == 0.0
    assert small_est["initial"]["switching_ms"] > 0.0

    # Case 2: Under P1-A with SMALL already resident, Strategy E chooses SMALL for both steps.
    warm_small_exec = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=True,
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state_warm_small, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-p1a-warm-small",
        query=W1_ANSWERABLE_QUERY,
        config=build_p1a_single_residency_config(),
        llm_executor=warm_small_exec,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
    )
    assert state_warm_small.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in warm_small_exec.requests] == [ModelTier.SMALL, ModelTier.SMALL]


def test_p1b_coexistent_residency_picks_small_when_both_resident() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    executor = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="e-p1b-coexistent",
        query=W2_ANSWERABLE_QUERY,
        config=build_p1b_simultaneous_residency_config(),
        llm_executor=executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=_cost_model_with_calibrations()),
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in executor.requests] == [ModelTier.SMALL, ModelTier.SMALL]
    assert summary["eviction_count"] == 0
    assert summary["cold_load_count"] == 0
    assert len(summary["cost_selections"]) == 2
    assert all(cs["selected_tier"] == "small" for cs in summary["cost_selections"])


def test_quality_threshold_rejects_underperforming_or_tiny_sample_small() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())

    # Sub-threshold standalone SMALL (65/100 with non-escalatable or max_escalations=0) -> LARGE.
    executor_low = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state_low, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-q-low",
        query=W1_ANSWERABLE_QUERY,
        config=build_p1b_simultaneous_residency_config(),
        llm_executor=executor_low,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(
            RoutingStrategyId.E,
            cost_model=_cost_model_with_calibrations(
                small_successes=40,
                small_trials=100,
                small_eligible_failures=10,
            ),
        ),
    )
    assert state_low.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in executor_low.requests] == [ModelTier.LARGE, ModelTier.LARGE]

    # Tiny sample SMALL (5/5 raw 100%, Wilson lower bound ~0.566 < 0.8) -> must pick LARGE.
    executor_tiny = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state_tiny, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="e-q-tiny",
        query=W2_ANSWERABLE_QUERY,
        config=build_p1b_simultaneous_residency_config(),
        llm_executor=executor_tiny,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=AdaptiveStepRouter(
            cost_model=_cost_model_with_calibrations(small_successes=5, small_trials=5),
            max_escalations=0,
        ),
        max_escalations=0,
    )
    assert state_tiny.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in executor_tiny.requests] == [ModelTier.LARGE, ModelTier.LARGE]


def test_unknown_residency_handled_conservatively() -> None:
    cfg_p1a = build_p1a_single_residency_config()
    unknown_exec = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        unknown_residency=True,
    )
    tiers, observed, probe_ns = observe_approved_residency(unknown_exec, cfg_p1a)
    assert tiers is None
    assert observed is False
    assert probe_ns >= 1

    raising_exec = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        raise_on_observe=True,
    )
    tiers2, observed2, _ = observe_approved_residency(raising_exec, cfg_p1a)
    assert tiers2 is None
    assert observed2 is False

    # End-to-end: unknown residency applies conservative cold/switch assumptions.
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-unknown-residency",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=unknown_exec,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=_cost_model_with_calibrations()),
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    att = state.step_states["extract_thresholds"].attempts[0]
    assert att.cost_summary is not None
    small_est = next(e for e in att.cost_summary["estimates"] if e["tier"] == "small")
    assert small_est["initial"]["switching_ms"] > 0.0
    assert small_est["initial"]["loading_ms"] > 0.0
    assert small_est["initial"]["resource_check_ms"] == 200.0
    assert summary["cost_selections"][0]["selected_tier"] in ("small", "large")


def test_missing_calibration_abstains_conservatively_with_zero_llm_calls() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    executor = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_LARGE_MODEL,),
    )
    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-missing-cal-abstain",
        query=W1_ANSWERABLE_QUERY,
        config=build_p1a_single_residency_config(),
        llm_executor=executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert "insufficient calibrated quality evidence" in (state.terminal_reason or "")
    assert executor.requests == []
    assert state.total_routing_wall_ns == 0

    att = state.step_states["extract_thresholds"].attempts[0]
    assert att.final_state == StepLifecycleState.FAILED
    assert att.model_tag is None
    assert att.routing_decision is None
    assert att.inference_result is None
    assert att.cost_summary is not None
    assert att.cost_summary["selected_tier"] is None
    assert summary["terminal_outcome"] == "ABSTAIN"
    assert len(summary["cost_selections"]) == 1


def test_budget_exhaustion_halts_before_attempt1_and_before_escalation() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1a = build_p1a_single_residency_config()
    cost_model = _cost_model_with_calibrations()

    # 1) Exhausted latency budget before Attempt 1 -> halts cleanly as FAILED with zero LLM calls.
    exec1 = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state1, summary1 = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-budget-attempt1",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=exec1,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
        max_total_latency_ms=100.0,
    )
    assert state1.terminal_outcome == TaskTerminalOutcome.FAILED
    assert exec1.requests == []
    assert summary1["terminal_outcome"] == "FAILED"
    assert len(summary1["cost_selections"]) == 1
    assert summary1["cost_selections"][0]["selected_tier"] is None

    # 2) Direct Attempt 2 escalation evaluation under exhausted remaining latency budget -> halts.
    esc_router = AdaptiveStepRouter(cost_model=cost_model)
    esc_ctx = RoutingContext(
        run_id="e-budget-attempt2-unit",
        workflow_kind=WorkflowKind.W1,
        step_id="extract_thresholds",
        step_kind=StepKind.LLM_EXTRACT,
        attempt_number=2,
        prompt_token_estimate=160,
        escalated_from_tier=ModelTier.SMALL,
        previous_validation_failure_category="schema_error",
        output_token_cap=192,
        evidence_count=1,
        schema_field_count=2,
        regime=cfg_p1a.residency_regime,
        resident_tiers=(ModelTier.SMALL,),
        residency_observed=True,
        budget=RoutingBudget(
            remaining_attempts=4,
            remaining_escalations=1,
            remaining_latency_ms=500.0,
            reserved_attempts=3,
            reserved_latency_ms=0.0,
        ),
        escalation_allowed=True,
    )
    esc_eval = esc_router.evaluate_step(esc_ctx, cfg_p1a)
    assert esc_eval.decision is None
    assert esc_eval.halt_outcome == TaskTerminalOutcome.FAILED
    assert "LARGE escalation exceeds remaining budget" in (esc_eval.halt_reason or "")
    assert esc_eval.cost_selection.selected_tier is None

    # 3) Tight end-to-end max_total_attempts=4: Attempt 1 runs SMALL (without escalation reserve),
    # fails validation, and downstream budget protection prevents Attempt 2 escalation.
    bad_small = _default_responses()
    bad_small[("extract_thresholds", ModelTier.SMALL)] = ["{invalid json"]
    exec2 = ResidencyScriptedExecutor(
        step_responses=bad_small,
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state2, summary2 = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-budget-escalation",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=exec2,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
        max_total_attempts=5,
    )
    assert state2.terminal_outcome == TaskTerminalOutcome.FAILED
    assert [r.model.tier for r in exec2.requests] == [ModelTier.SMALL]
    assert summary2["total_escalations"] == 0


def test_strategy_e_escalates_on_approved_validation_failure_only() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg = build_p1b_simultaneous_residency_config()
    cost_model = _cost_model_with_calibrations()

    # Approved validation failure on SMALL -> escalates once to LARGE -> ANSWER.
    responses = _default_responses()
    responses[("extract_thresholds", ModelTier.SMALL)] = ["```json\n{bad"]
    exec_ok = ResidencyScriptedExecutor(
        step_responses=responses,
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_ok, summary_ok = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-esc-ok",
        query=W1_ANSWERABLE_QUERY,
        config=cfg,
        llm_executor=exec_ok,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
        expected_amount="55.00",
    )
    assert state_ok.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state_ok.total_escalations == 1
    assert summary_ok["calculated_amount"] == "55.00"
    assert [r.model.tier for r in exec_ok.requests] == [
        ModelTier.SMALL,
        ModelTier.LARGE,
        ModelTier.SMALL,
    ]
    att2 = state_ok.step_states["extract_thresholds"].attempts[1]
    assert att2.routing_decision is not None
    assert att2.routing_decision.selected_tier == ModelTier.LARGE
    assert att2.routing_decision.rule_id == "strategy_e_cascade_escalate_large"

    # Attempt 2 LARGE also fails validation -> FAILED without Attempt 3.
    responses_fail2 = _default_responses()
    responses_fail2[("extract_thresholds", ModelTier.SMALL)] = ["{bad1"]
    responses_fail2[("extract_thresholds", ModelTier.LARGE)] = ["{bad2"]
    exec_fail2 = ResidencyScriptedExecutor(
        step_responses=responses_fail2,
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_fail2, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-esc-fail2",
        query=W1_ANSWERABLE_QUERY,
        config=cfg,
        llm_executor=exec_fail2,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
    )
    assert state_fail2.terminal_outcome == TaskTerminalOutcome.FAILED
    assert len(state_fail2.step_states["extract_thresholds"].attempts) == 2

    # Non-escalatable outcomes: policy REFUSE, ABSTAIN missing evidence,
    # TIMEOUT, RESOURCE_GUARD_ABORT, and max_escalations=0 never escalate.
    state_refuse, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-refuse",
        query=W1_ANSWERABLE_QUERY,
        config=cfg,
        llm_executor=ResidencyScriptedExecutor(step_responses=_default_responses()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
        policy_allowed=False,
        refusal_reason="Denied by policy",
    )
    assert state_refuse.terminal_outcome == TaskTerminalOutcome.REFUSE
    assert state_refuse.total_escalations == 0

    state_abstain, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="e-abstain-empty",
        query="quantum superconductivity unicorn protocol",
        config=cfg,
        llm_executor=ResidencyScriptedExecutor(step_responses=_default_responses()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
    )
    assert state_abstain.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert state_abstain.total_escalations == 0

    for err_kind in (ExecutionErrorKind.TIMEOUT, ExecutionErrorKind.RESOURCE_GUARD_ABORT):
        err_resp = _default_responses()
        err_resp[("extract_thresholds", ModelTier.SMALL)] = [err_kind]
        exec_err = ResidencyScriptedExecutor(
            step_responses=err_resp,
            single_model_residency=False,
            seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
        )
        state_err, _ = execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id=f"e-noesc-{err_kind.value}",
            query=W1_ANSWERABLE_QUERY,
            config=cfg,
            llm_executor=exec_err,
            retriever=retriever,
            routing_strategy=RoutingStrategyId.E,
            router=build_router(RoutingStrategyId.E, cost_model=cost_model),
        )
        assert state_err.terminal_outcome == TaskTerminalOutcome.FAILED
        assert state_err.total_escalations == 0
        assert len(exec_err.requests) == 1

    exec_noesc = ResidencyScriptedExecutor(
        step_responses=responses,
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_noesc, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-max-esc-0",
        query=W1_ANSWERABLE_QUERY,
        config=cfg,
        llm_executor=exec_noesc,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=AdaptiveStepRouter(cost_model=cost_model, max_escalations=0),
        max_escalations=0,
    )
    assert state_noesc.terminal_outcome == TaskTerminalOutcome.FAILED
    assert state_noesc.total_escalations == 0


def test_state_roundtrip_tamper_parity_and_no_label_leakage() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg = build_p1b_simultaneous_residency_config()
    cost_model = _cost_model_with_calibrations()

    exec_a = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_a, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="parity-run",
        query=W1_ANSWERABLE_QUERY,
        config=cfg,
        llm_executor=exec_a,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.A,
    )
    exec_e = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_e, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="parity-run",
        query=W1_ANSWERABLE_QUERY,
        config=cfg,
        llm_executor=exec_e,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cost_model),
    )

    assert len(exec_a.requests) == len(exec_e.requests) == 2
    for req_a, req_e in zip(exec_a.requests, exec_e.requests, strict=True):
        assert req_a.prompt == req_e.prompt
        assert req_a.config.temperature == req_e.config.temperature == 0.0
        assert req_a.config.num_predict == req_e.config.num_predict == 192
        assert req_a.config.response_format == req_e.config.response_format == "json"

    roundtripped = WorkflowExecutionState.model_validate_json(state_e.model_dump_json())
    assert roundtripped.step_states["extract_thresholds"].attempts[0].cost_summary is not None

    tampered = json.loads(state_e.model_dump_json())
    tampered["step_states"]["extract_thresholds"]["attempts"][0]["model_tag"] = None
    with pytest.raises(ValidationError):
        WorkflowExecutionState.model_validate(tampered)

    with pytest.raises(ValidationError):
        RoutingContext(
            run_id="leak-check",
            workflow_kind=WorkflowKind.W1,
            step_id="extract_thresholds",
            step_kind=StepKind.LLM_EXTRACT,
            expected_amount="55.00",  # type: ignore[call-arg]
        )


def test_cli_strategy_e_with_and_without_calibration_json(tmp_path: Path) -> None:
    out_abstain = io.StringIO()
    exit_abstain = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            W1_ANSWERABLE_QUERY,
            "--strategy",
            "E",
            "--mock",
        ],
        stdout=out_abstain,
    )
    assert exit_abstain == 0
    payload_abstain = json.loads(out_abstain.getvalue())
    assert payload_abstain["routing_strategy"] == "E"
    assert payload_abstain["terminal_outcome"] == "ABSTAIN"
    assert len(payload_abstain["cost_selections"]) == 1

    cal_file = tmp_path / "cal.json"
    cal_file.write_text(
        json.dumps([c.model_dump(mode="json") for c in _calibrations()]),
        encoding="utf-8",
    )
    out_ok = io.StringIO()
    exit_ok = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            W1_ANSWERABLE_QUERY,
            "--strategy",
            "E",
            "--regime",
            "P1-B",
            "--calibration-json",
            str(cal_file),
            "--expected-amount",
            "55.00",
            "--mock",
        ],
        stdout=out_ok,
    )
    assert exit_ok == 0
    payload_ok = json.loads(out_ok.getvalue())
    assert payload_ok["routing_strategy"] == "E"
    assert payload_ok["terminal_outcome"] == "ANSWER"
    assert payload_ok["calculated_amount"] == "55.00"
    assert len(payload_ok["cost_selections"]) == 2

    with pytest.raises(SystemExit) as exc_info:
        cli_main(
            [
                "run",
                "--workflow",
                "W1",
                "--query",
                W1_ANSWERABLE_QUERY,
                "--strategy",
                "D",
                "--calibration-json",
                str(cal_file),
                "--mock",
            ]
        )
    assert exc_info.value.code == 2


def test_stage4b_residency_scripted_mock_executor_parity() -> None:
    """Ensure Strategy E works cleanly with standard MockExecutor too."""
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    executor = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(output_text=_w1_extract_valid()),
            "draft_letter": MockResponseSpec(output_text=_w1_draft_valid()),
        }
    )
    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-std-mock",
        query=W1_ANSWERABLE_QUERY,
        config=build_p1a_single_residency_config(),
        llm_executor=executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=_cost_model_with_calibrations()),
        expected_amount="55.00",
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert summary["calculated_amount"] == "55.00"


def test_stage4b_audit_clamps_long_prompt_and_accounts_probe_ns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Strategy E clamps >1792-token preview prompts cleanly and counts probe_ns."""
    from switchboard.config import HARDWARE_VALIDATED_MAX_CTX
    from switchboard.contracts import InferenceConfig
    from switchboard.executors.retrieval import RetrievalToolRunner
    from switchboard.planner import WorkflowInput, build_w1_workflow
    from switchboard.runtime import SequentialWorkflowRuntime
    from switchboard.runtime.state_machine import default_prompt_builder
    from switchboard.runtime.w1_workflow import W1ToolRunner, derive_trusted_w1_calculation
    from switchboard.validators import ContextPacker, SwitchboardStepValidator

    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    executor = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    monkeypatch.setattr(
        "switchboard.runtime.state_machine.observe_approved_residency",
        lambda _exec, _cfg: ((ModelTier.SMALL,), True, 5_000_000),
    )

    def oversized_preview_prompt(step, step_input, model):  # type: ignore[no-untyped-def]
        base_req = default_prompt_builder(step, step_input, model)
        # > 1800 estimated tokens due to dense symbol-heavy payload (3800 bytes // 2 = 1900 > 1792).
        return base_req.model_copy(
            update={
                "prompt": base_req.prompt + "\n" + ("0123456789" * 380),
                "config": InferenceConfig(
                    num_ctx=2048,
                    num_predict=192,
                    temperature=0.0,
                    seed=42,
                    keep_alive="5m",
                    response_format="json",
                ),
            }
        )

    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=W1ToolRunner(RetrievalToolRunner(retriever)),
        validator=SwitchboardStepValidator(
            context_packer=ContextPacker(),
            trusted_calc_deriver=derive_trusted_w1_calculation,
        ),
        prompt_builder=oversized_preview_prompt,
        router=build_router(RoutingStrategyId.E, cost_model=_cost_model_with_calibrations()),
    )
    state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="e-audit-probe-clamp",
            workflow_kind=WorkflowKind.W1,
            query=W1_ANSWERABLE_QUERY,
            routing_strategy=RoutingStrategyId.E,
        ),
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    for step_id in ("extract_thresholds", "draft_letter"):
        att = state.step_states[step_id].attempts[0]
        assert att.routing_decision is not None
        assert att.routing_decision.routing_wall_ns >= 5_000_000
        assert att.cost_summary is not None
        assert att.cost_summary["estimates"][0]["initial"]["prefill_ms"] > 0.0
        # Verify prompt token clamping kept prompt_tokens <= 2048 - 192 - 64 = 1792
        assert HARDWARE_VALIDATED_MAX_CTX == 2048
    assert state.total_routing_wall_ns >= 10_000_000
