"""Stage 4C deterministic offline tests for Strategy F request-level adaptive routing."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from tests.router.test_strategy_e_adaptive import (
    W1_ANSWERABLE_QUERY,
    W2_ANSWERABLE_QUERY,
    ResidencyScriptedExecutor,
    _default_responses,
)

from switchboard.cli import main as cli_main
from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionErrorKind,
    ModelTier,
    RoutingStrategyId,
    TaskTerminalOutcome,
)
from switchboard.executors import DeterministicBM25Retriever, build_dev_corpus
from switchboard.planner import StepKind, WorkflowExecutionState, WorkflowInput, WorkflowKind
from switchboard.router import (
    AdaptiveCostModel,
    AdaptiveRequestRouter,
    QualityCalibration,
    RoutingContext,
    StepComplexity,
    build_router,
    stage0_p1_timings,
)
from switchboard.runtime import execute_workflow


def _calibrations(
    *,
    extract_small: tuple[int, int] = (99, 100),
    draft_small: tuple[int, int] = (99, 100),
    draft_small_elig_fail: int | None = None,
    qa_small: tuple[int, int] = (99, 100),
    summary_small: tuple[int, int] = (99, 100),
    large_pair: tuple[int, int] = (99, 100),
) -> tuple[QualityCalibration, ...]:
    small_map = {
        StepKind.LLM_EXTRACT: extract_small,
        StepKind.LLM_DRAFT: draft_small,
        StepKind.LLM_QA: qa_small,
        StepKind.LLM_SUMMARY: summary_small,
    }
    items: list[QualityCalibration] = []
    for sk, (s_ok, s_n) in small_map.items():
        elig_fail = (
            draft_small_elig_fail
            if sk == StepKind.LLM_DRAFT and draft_small_elig_fail is not None
            else (s_n - s_ok)
        )
        for complexity in tuple(StepComplexity):
            items.append(
                QualityCalibration(
                    step_kind=sk,
                    complexity=complexity,
                    tier=ModelTier.SMALL,
                    after_small_failure=False,
                    task_count=s_n,
                    successes=s_ok,
                    eligible_failures=elig_fail,
                    max_prompt_tokens=2048,
                    max_output_tokens=256,
                    max_evidence_count=32,
                    max_schema_fields=64,
                    development_source="synthetic_stage4c_dev_fixture",
                )
            )
            l_ok, l_n = large_pair
            items.append(
                QualityCalibration(
                    step_kind=sk,
                    complexity=complexity,
                    tier=ModelTier.LARGE,
                    after_small_failure=False,
                    task_count=l_n,
                    successes=l_ok,
                    eligible_failures=l_n - l_ok,
                    max_prompt_tokens=2048,
                    max_output_tokens=256,
                    max_evidence_count=32,
                    max_schema_fields=64,
                    development_source="synthetic_stage4c_dev_fixture",
                )
            )
            items.append(
                QualityCalibration(
                    step_kind=sk,
                    complexity=complexity,
                    tier=ModelTier.LARGE,
                    after_small_failure=True,
                    task_count=l_n,
                    successes=l_ok,
                    eligible_failures=l_n - l_ok,
                    max_prompt_tokens=2048,
                    max_output_tokens=256,
                    max_evidence_count=32,
                    max_schema_fields=64,
                    development_source="synthetic_stage4c_dev_fixture",
                )
            )
    return tuple(items)


def _cost_model(**kwargs: tuple[int, int]) -> AdaptiveCostModel:
    return AdaptiveCostModel(timings=stage0_p1_timings(), quality=_calibrations(**kwargs))


def test_request_level_consistency_and_warm_reuse_without_double_counting() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1a = build_p1a_single_residency_config()
    cost_model = _cost_model()

    # Empty initial residency under P1-A: Step 1 loads cold SMALL (1956.02ms),
    # Step 2 reuses warm SMALL (17.13ms, 0 switch_ms) without double-counting cold load.
    executor = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=True,
        seed_models=(),
    )
    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-p1a-cold-small",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cost_model),
        expected_amount="55.00",
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state.fixed_model_tier is None
    assert summary["routing_strategy"] == "F"
    assert summary["model_tier"] == "small"
    assert summary["calculated_amount"] == "55.00"
    assert [r.model.tier for r in executor.requests] == [ModelTier.SMALL, ModelTier.SMALL]

    # Single initial residency probe before first LLM step; Step 2 reuses without re-probing.
    # Executor itself still observes before/after during mock execute calls (4 total calls),
    # while observe_approved_residency only probed once upfront.
    att1 = state.step_states["extract_thresholds"].attempts[0]
    att2 = state.step_states["draft_letter"].attempts[0]
    assert att1.routing_decision is not None
    assert att1.routing_decision.rule_id == "strategy_f_request_small"
    assert att2.routing_decision is not None
    assert att2.routing_decision.rule_id == "strategy_f_request_reuse_small"
    assert att1.cost_summary is not None
    assert att2.cost_summary is None
    assert len(summary["cost_selections"]) == 1

    small_plan = next(e for e in att1.cost_summary["estimates"] if e["tier"] == "small")
    assert len(small_plan["steps"]) == 2
    assert small_plan["steps"][0]["initial"]["loading_ms"] == 1956.02
    assert small_plan["steps"][1]["initial"]["loading_ms"] == 17.13
    assert small_plan["steps"][1]["initial"]["switching_ms"] == 0.0
    assert small_plan["steps"][1]["initial"]["resource_check_ms"] == 100.0
    assert state.step_states["retrieve_policy"].attempts[0].routing_decision is None
    assert state.step_states["calculate_amount"].attempts[0].routing_decision is None
    assert state.step_states["validate_letter"].attempts[0].routing_decision is None


def test_request_level_warm_large_wins_when_short_decode_avoids_swap() -> None:
    cfg_p1a = build_p1a_single_residency_config()
    router = AdaptiveRequestRouter(cost_model=_cost_model(), default_output_token_cap=16)

    # With short 16-token output cap and LARGE already resident under P1-A, paying 2719ms
    # swap + unload + dual resource checks to use SMALL costs more than keeping warm LARGE.
    contexts = (
        RoutingContext(
            run_id="f-short-large",
            workflow_kind=WorkflowKind.W2,
            step_id="answer_with_citations",
            step_kind=StepKind.LLM_QA,
            attempt_number=1,
            prompt_token_estimate=128,
            output_token_cap=16,
            evidence_count=1,
            schema_field_count=3,
            regime=cfg_p1a.residency_regime,
            resident_tiers=(ModelTier.LARGE,),
            residency_observed=True,
        ),
        RoutingContext(
            run_id="f-short-large",
            workflow_kind=WorkflowKind.W2,
            step_id="structured_summary",
            step_kind=StepKind.LLM_SUMMARY,
            attempt_number=1,
            prompt_token_estimate=None,
            output_token_cap=16,
            evidence_count=1,
            schema_field_count=3,
            regime=cfg_p1a.residency_regime,
            resident_tiers=(ModelTier.LARGE,),
            residency_observed=True,
        ),
    )
    eval_res = router.evaluate_request(contexts, cfg_p1a)
    assert eval_res.selected_tier == ModelTier.LARGE
    assert eval_res.decision is not None
    assert eval_res.decision.selected_tier == ModelTier.LARGE


def test_e_vs_f_unavoidable_step_vs_request_divergence_under_mixed_quality() -> None:
    """Under identical features/calibration where step 1 fits SMALL and step 2 needs LARGE:
    Strategy F selects LARGE for the entire workflow (union bound), while E mixes SMALL + LARGE.
    """
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1b = build_p1b_simultaneous_residency_config()
    mixed_cost_model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=_calibrations(
            extract_small=(99, 100),
            draft_small=(40, 100),
            draft_small_elig_fail=10,
        ),
    )

    exec_e = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_e, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="div-e",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_e,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=mixed_cost_model),
    )
    assert state_e.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in exec_e.requests] == [ModelTier.SMALL, ModelTier.LARGE]

    exec_f = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_f, summary_f = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="div-f",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_f,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=mixed_cost_model),
    )
    assert state_f.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in exec_f.requests] == [ModelTier.LARGE, ModelTier.LARGE]
    assert summary_f["model_tier"] == "large"


def test_f_tiny_sample_and_missing_calibration_and_unknown_residency() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1a = build_p1a_single_residency_config()

    # 1) Tiny sample SMALL (5/5 -> Wilson lower < 0.8) rejects SMALL, selects LARGE.
    exec_tiny = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state_tiny, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="f-tiny-sample",
        query=W2_ANSWERABLE_QUERY,
        config=build_p1b_simultaneous_residency_config(),
        llm_executor=exec_tiny,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(
            RoutingStrategyId.F,
            cost_model=_cost_model(qa_small=(5, 5), summary_small=(5, 5)),
        ),
    )
    assert state_tiny.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in exec_tiny.requests] == [ModelTier.LARGE, ModelTier.LARGE]

    # 2) Missing calibration abstains conservatively before any LLM call.
    exec_missing = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_LARGE_MODEL,),
    )
    state_missing, summary_missing = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-missing-cal",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=exec_missing,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
    )
    assert state_missing.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert "insufficient calibrated quality evidence" in (state_missing.terminal_reason or "")
    assert exec_missing.requests == []
    assert state_missing.total_routing_wall_ns == 0
    assert summary_missing["model_tier"] == "unselected"
    assert len(summary_missing["cost_selections"]) == 1

    # 3) Unknown residency applies conservative switch+unload+dual-check on Step 1 under P1-A,
    # then propagates warm SMALL reuse on Step 2 without double-counting switch overhead.
    exec_unknown = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        unknown_residency=True,
    )
    state_unknown, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-unknown-res",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=exec_unknown,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=_cost_model()),
    )
    assert state_unknown.terminal_outcome == TaskTerminalOutcome.ANSWER
    cs = state_unknown.step_states["extract_thresholds"].attempts[0].cost_summary
    assert cs is not None
    small_est = next(e for e in cs["estimates"] if e["tier"] == "small")
    assert small_est["steps"][0]["initial"]["switching_ms"] > 0.0
    assert small_est["steps"][0]["initial"]["resource_check_ms"] == 200.0
    assert small_est["steps"][1]["initial"]["switching_ms"] == 0.0
    assert small_est["steps"][1]["initial"]["loading_ms"] == 17.13


def test_f_budget_exhaustion_and_exact_non_llm_attempt_reservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1a = build_p1a_single_residency_config()
    cm = _cost_model()

    # 1) Exhausted latency budget before Step 1 -> halts cleanly as FAILED with zero LLM calls.
    exec_tight = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state_tight, summary_tight = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-tight-latency",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=exec_tight,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
        max_total_latency_ms=100.0,
    )
    assert state_tight.terminal_outcome == TaskTerminalOutcome.FAILED
    assert exec_tight.requests == []
    assert summary_tight["cost_selections"][0]["selected_tier"] is None

    # 2) Tight exact attempt budget (5 attempts == 5 W1 steps): reserves 2 non-LLM steps
    # without double-counting draft_letter, so Strategy F executes cleanly to ANSWER.
    exec_exact = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state_exact, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-exact-5-attempts",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=exec_exact,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
        max_total_attempts=5,
    )
    assert state_exact.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in exec_exact.requests] == [ModelTier.SMALL, ModelTier.SMALL]

    # 3) Latency budget exhausted mid-workflow (after Step 1) halts Step 2 before calling LLM.
    base_clock = {"extra_ns": 0}
    from time import perf_counter_ns as real_clock

    monkeypatch.setattr(
        "switchboard.runtime.state_machine.perf_counter_ns",
        lambda: real_clock() + base_clock["extra_ns"],
    )

    class MidBudgetExec(ResidencyScriptedExecutor):
        def execute(self, request):  # type: ignore[override]
            res = super().execute(request)
            if request.step_id == "extract_thresholds":
                base_clock["extra_ns"] = 20_000_000_000  # 20s simulated elapsed after Step 1
            return res

    exec_mid = MidBudgetExec(
        step_responses=_default_responses(),
        seed_models=(VERIFIED_SMALL_MODEL,),
    )
    state_mid, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-mid-budget-halt",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1a,
        llm_executor=exec_mid,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
        max_total_latency_ms=10_000.0,
    )
    assert state_mid.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "cumulative latency or attempt budget exhausted" in (state_mid.terminal_reason or "")
    assert [r.step_id for r in exec_mid.requests] == ["extract_thresholds"]
    assert state_mid.step_states["draft_letter"].attempts[0].model_tag is None


def test_f_no_cascade_escalation_and_matches_failure_outcomes() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1b = build_p1b_simultaneous_residency_config()
    cm = _cost_model()

    # Single-tier enforcement: SMALL validation error must NOT escalate to LARGE under Strategy F.
    bad_small = _default_responses()
    bad_small[("extract_thresholds", ModelTier.SMALL)] = ["{bad json"]
    exec_bad = ResidencyScriptedExecutor(
        step_responses=bad_small,
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_bad, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-no-escalate",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_bad,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
    )
    assert state_bad.terminal_outcome == TaskTerminalOutcome.FAILED
    assert state_bad.total_escalations == 0
    assert [r.model.tier for r in exec_bad.requests] == [ModelTier.SMALL]

    # Policy REFUSE and empty retrieval ABSTAIN perform 0 LLM calls.
    state_refuse, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-refuse",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=ResidencyScriptedExecutor(step_responses=_default_responses()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
        policy_allowed=False,
        refusal_reason="Denied by policy.",
    )
    assert state_refuse.terminal_outcome == TaskTerminalOutcome.REFUSE

    state_abstain, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="f-abstain",
        query="quantum superconductivity unicorn protocol",
        config=cfg_p1b,
        llm_executor=ResidencyScriptedExecutor(step_responses=_default_responses()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
    )
    assert state_abstain.terminal_outcome == TaskTerminalOutcome.ABSTAIN

    # Infrastructure errors never retry or escalate.
    err_resp = _default_responses()
    err_resp[("extract_thresholds", ModelTier.SMALL)] = [ExecutionErrorKind.TIMEOUT]
    exec_err = ResidencyScriptedExecutor(
        step_responses=err_resp,
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_err, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-timeout",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_err,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
    )
    assert state_err.terminal_outcome == TaskTerminalOutcome.FAILED
    assert len(exec_err.requests) == 1


def test_f_parity_probe_wall_accounting_roundtrip_and_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1b = build_p1b_simultaneous_residency_config()
    cm = _cost_model()

    # Parity: identical prompts and generation config across E and F on W2 when both select SMALL.
    exec_e = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_e, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="ef-parity",
        query=W2_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_e,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=cm),
    )

    monkeypatch.setattr(
        "switchboard.runtime.state_machine.observe_approved_residency",
        lambda _exec, _cfg: ((ModelTier.SMALL, ModelTier.LARGE), True, 7_000_000),
    )
    exec_f = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_f, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="ef-parity",
        query=W2_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_f,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=cm),
    )
    assert state_e.terminal_outcome == state_f.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert len(exec_e.requests) == len(exec_f.requests) == 2
    for req_e, req_f in zip(exec_e.requests, exec_f.requests, strict=True):
        assert req_e.prompt == req_f.prompt
        assert req_e.config == req_f.config

    # Probe_ns accounted ONCE on Step 1 routing_wall_ns, NOT doubled on Step 2 reuse.
    att1_ns = state_f.step_states["answer_with_citations"].attempts[0].routing_decision
    att2_ns = state_f.step_states["structured_summary"].attempts[0].routing_decision
    assert att1_ns is not None and att2_ns is not None
    assert att1_ns.routing_wall_ns >= 7_000_000
    assert att2_ns.routing_wall_ns < 7_000_000

    # Roundtrip + tamper rejection.
    roundtripped = WorkflowExecutionState.model_validate_json(state_f.model_dump_json())
    assert roundtripped.routing_strategy == RoutingStrategyId.F

    tampered_fixed = json.loads(state_f.model_dump_json())
    tampered_fixed["fixed_model_tier"] = "small"
    with pytest.raises(ValidationError, match="fixed_model_tier"):
        WorkflowExecutionState.model_validate(tampered_fixed)

    # CLI --strategy F (missing calibration -> ABSTAIN; --calibration-json -> ANSWER).
    monkeypatch.undo()
    out_abstain = io.StringIO()
    code_abstain = cli_main(
        ["run", "--workflow", "W2", "--query", W2_ANSWERABLE_QUERY, "--strategy", "F", "--mock"],
        stdout=out_abstain,
    )
    assert code_abstain == 0
    payload_abs = json.loads(out_abstain.getvalue())
    assert payload_abs["routing_strategy"] == "F"
    assert payload_abs["terminal_outcome"] == "ABSTAIN"

    cal_file = tmp_path / "cal_f.json"
    cal_file.write_text(
        json.dumps([c.model_dump(mode="json") for c in _calibrations()]),
        encoding="utf-8",
    )
    out_ok = io.StringIO()
    code_ok = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            W1_ANSWERABLE_QUERY,
            "--strategy",
            "F",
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
    assert code_ok == 0
    payload_ok = json.loads(out_ok.getvalue())
    assert payload_ok["routing_strategy"] == "F"
    assert payload_ok["terminal_outcome"] == "ANSWER"
    assert payload_ok["calculated_amount"] == "55.00"
    assert payload_ok["model_tier"] == "small"
    assert len(payload_ok["cost_selections"]) == 1

    # Invalid Strategy F configuration checks: fixed_model_tier or max_escalations rejected.
    with pytest.raises(ValidationError):
        WorkflowInput(
            run_id="bad-f",
            workflow_kind=WorkflowKind.W1,
            query=W1_ANSWERABLE_QUERY,
            routing_strategy=RoutingStrategyId.F,
            fixed_model_tier=ModelTier.SMALL,
        )
    with pytest.raises(ValueError, match="max_escalations"):
        build_router(RoutingStrategyId.F, max_escalations=1)


def test_stage4c_audit_matched_no_escalation_e_vs_f_parity() -> None:
    """Matched no-escalation comparison (E with max_escalations=0 vs F) isolates granularity."""
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cfg_p1b = build_p1b_simultaneous_residency_config()
    mixed_cm = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=_calibrations(extract_small=(99, 100), draft_small=(65, 100)),
    )

    # With max_escalations=0 enforced even on a default AdaptiveStepRouter, E sees
    # escalation_allowed=False in features -> picks SMALL on step 1 and LARGE on step 2.
    exec_e_noesc = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_e, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="e-noesc-matched",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_e_noesc,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.E,
        router=build_router(RoutingStrategyId.E, cost_model=mixed_cm),
        max_escalations=0,
    )
    assert state_e.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state_e.total_escalations == 0
    assert [r.model.tier for r in exec_e_noesc.requests] == [ModelTier.SMALL, ModelTier.LARGE]
    step1_cs = state_e.step_states["extract_thresholds"].attempts[0].cost_summary
    assert step1_cs is not None
    assert step1_cs["estimates"][0]["escalation_enabled"] is False

    # Identical no-escalation calibration under F selects [LARGE, LARGE] at request level.
    exec_f = ResidencyScriptedExecutor(
        step_responses=_default_responses(),
        single_model_residency=False,
        seed_models=(VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL),
    )
    state_f, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="f-matched",
        query=W1_ANSWERABLE_QUERY,
        config=cfg_p1b,
        llm_executor=exec_f,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.F,
        router=build_router(RoutingStrategyId.F, cost_model=mixed_cm),
    )
    assert state_f.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert [r.model.tier for r in exec_f.requests] == [ModelTier.LARGE, ModelTier.LARGE]
