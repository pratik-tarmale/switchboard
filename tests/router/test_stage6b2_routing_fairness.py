"""Stage 6B.2 regressions: E/F causal future bounds, prompt-envelope fallback, and fairness."""

from __future__ import annotations

import json
from pathlib import Path

from switchboard.config import (
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import ModelTier, TaskTerminalOutcome
from switchboard.executors import (
    CorpusDocument,
    CorpusPassage,
    DeterministicBM25Retriever,
    FrozenCorpus,
)
from switchboard.executors.mock import MockExecutor, MockResponseSpec
from switchboard.planner import StepKind, WorkflowKind
from switchboard.router import (
    AdaptiveCostModel,
    AdaptiveRequestRouter,
    AdaptiveStepRouter,
    CostPolicy,
    QualityCalibration,
    RecoveryPolicyMode,
    RoutingBudget,
    RoutingContext,
    StepComplexity,
    load_quality_calibrations,
    stage0_p1_timings,
)
from switchboard.runtime.pipeline import execute_workflow

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STAGE6B1_CAL_PATH = (
    _REPO_ROOT / "bench" / "results" / "stage6b1" / "stage6b1_dev_calibration_20261207T211032Z.json"
)


def _cal_cell(
    step_kind: StepKind,
    tier: ModelTier,
    *,
    max_prompt: int = 1130,
    max_evidence: int = 4,
    successes: int = 18,
    task_count: int = 20,
) -> QualityCalibration:
    return QualityCalibration(
        step_kind=step_kind,
        complexity=StepComplexity.COMPLEX,
        tier=tier,
        after_small_failure=False,
        task_count=task_count,
        successes=successes,
        eligible_failures=task_count - successes,
        max_prompt_tokens=max_prompt,
        max_output_tokens=192,
        max_evidence_count=max_evidence,
        max_schema_fields=3,
        development_source="synthetic_unit_fixture_not_measurement",
    )


def test_within_ctx_prompt_fallback_preserves_uncertainty_and_abstain_guards() -> None:
    cfg = build_p1b_simultaneous_residency_config()
    cals = (
        _cal_cell(StepKind.LLM_QA, ModelTier.SMALL, max_prompt=1130, successes=11),
        _cal_cell(StepKind.LLM_QA, ModelTier.LARGE, max_prompt=1130, successes=15),
        _cal_cell(StepKind.LLM_SUMMARY, ModelTier.SMALL, max_prompt=1247, successes=16),
        _cal_cell(StepKind.LLM_SUMMARY, ModelTier.LARGE, max_prompt=1305, successes=15),
    )
    budget = RoutingBudget(
        remaining_attempts=6,
        remaining_escalations=3,
        remaining_latency_ms=120_000.0,
    )
    ctx_oob_prompt = RoutingContext(
        run_id="r-prompt",
        workflow_kind=WorkflowKind.W2,
        step_id="answer_with_citations",
        step_kind=StepKind.LLM_QA,
        attempt_number=1,
        prompt_token_estimate=1159,
        output_token_cap=192,
        evidence_count=4,
        schema_field_count=3,
        regime=cfg.residency_regime,
        resident_tiers=(),
        residency_observed=True,
        budget=budget,
    )
    ctx_fut_ok = RoutingContext(
        run_id="r-prompt",
        workflow_kind=WorkflowKind.W2,
        step_id="structured_summary",
        step_kind=StepKind.LLM_SUMMARY,
        attempt_number=1,
        prompt_token_estimate=1280,
        output_token_cap=192,
        evidence_count=4,
        schema_field_count=3,
        regime=cfg.residency_regime,
        resident_tiers=(),
        residency_observed=True,
        budget=budget,
    )

    # 1. Strict comparators NEVER extrapolate and still ABSTAIN when prompt > calibrated max.
    for mode in (
        RecoveryPolicyMode.STRICT_WILSON_ABSTAIN,
        RecoveryPolicyMode.BETA_PENALIZED_ABSTAIN,
    ):
        strict_model = AdaptiveCostModel(
            timings=stage0_p1_timings(),
            quality=cals,
            policy=CostPolicy(recovery_mode=mode, beta_penalty_z=0.0),
        )
        assert (
            AdaptiveStepRouter(cost_model=strict_model).evaluate_step(ctx_oob_prompt, cfg).decision
            is None
        )
        assert (
            AdaptiveRequestRouter(cost_model=strict_model)
            .evaluate_request((ctx_oob_prompt, ctx_fut_ok), cfg)
            .decision
            is None
        )

    # 2. Recovery fallback routes both E and F to LARGE while keeping probabilities un-extrapolated.
    rec_model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=cals,
        policy=CostPolicy(
            recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
            beta_penalty_z=0.0,
            allow_within_ctx_prompt_fallback=True,
        ),
    )
    e_eval = AdaptiveStepRouter(cost_model=rec_model).evaluate_step(ctx_oob_prompt, cfg)
    f_eval = AdaptiveRequestRouter(cost_model=rec_model).evaluate_request(
        (ctx_oob_prompt, ctx_fut_ok), cfg
    )
    assert e_eval.decision is not None and e_eval.decision.selected_tier == ModelTier.LARGE
    assert e_eval.cost_selection.used_fallback is True
    assert all(est.success.mean is None for est in e_eval.cost_selection.estimates)
    assert f_eval.decision is not None and f_eval.decision.selected_tier == ModelTier.LARGE
    assert f_eval.cost_selection.used_fallback is True
    assert f_eval.cost_selection.estimates[1].steps[0].success.mean is None

    original = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=cals,
        policy=CostPolicy(recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK),
    )
    assert (
        AdaptiveStepRouter(cost_model=original).evaluate_step(ctx_oob_prompt, cfg).decision is None
    )
    assert (
        AdaptiveRequestRouter(cost_model=original)
        .evaluate_request((ctx_oob_prompt, ctx_fut_ok), cfg)
        .decision
        is None
    )
    for updates in ({"evidence_count": 5}, {"schema_field_count": 4}, {"output_token_cap": 193}):
        unsupported = ctx_oob_prompt.model_copy(update=updates)
        assert (
            AdaptiveStepRouter(cost_model=rec_model).evaluate_step(unsupported, cfg).decision
            is None
        )
        assert (
            AdaptiveRequestRouter(cost_model=rec_model)
            .evaluate_request((unsupported, ctx_fut_ok), cfg)
            .decision
            is None
        )
    empty = AdaptiveCostModel(timings=stage0_p1_timings(), quality=(), policy=rec_model.policy)
    assert AdaptiveStepRouter(cost_model=empty).evaluate_step(ctx_oob_prompt, cfg).decision is None
    exhausted = ctx_oob_prompt.model_copy(
        update={"budget": budget.model_copy(update={"remaining_latency_ms": 1.0})}
    )
    assert AdaptiveStepRouter(cost_model=rec_model).evaluate_step(exhausted, cfg).decision is None

    # 3. Structural mismatch (evidence_count > max_evidence_count) STILL abstains cleanly.
    ctx_oob_ev = ctx_oob_prompt.model_copy(update={"evidence_count": 5})
    assert AdaptiveStepRouter(cost_model=rec_model).evaluate_step(ctx_oob_ev, cfg).decision is None
    assert (
        AdaptiveRequestRouter(cost_model=rec_model)
        .evaluate_request((ctx_oob_ev, ctx_fut_ok), cfg)
        .decision
        is None
    )


def test_strategy_f_causal_future_preview_never_exposes_step1_output() -> None:
    p0 = CorpusPassage(
        passage_id="p0",
        doc_id="doc_causal",
        section_heading="Policy",
        ordinal=0,
        text=(
            "Archive lockers hold items for 14 days for active researchers. "
            "Visitors require an escort."
        ),
    )
    p1 = CorpusPassage(
        passage_id="p1",
        doc_id="doc_causal",
        section_heading="Notes",
        ordinal=1,
        text="Locker access closes at 17:00 on Fridays.",
    )
    corpus = FrozenCorpus(
        corpus_id="causal_test_v1",
        corpus_kind="unit_test",
        documents=(
            CorpusDocument(
                doc_id="doc_causal",
                title="Archive Locker Policy",
                source_uri="corpus://test/causal",
                doc_family="locker_policy",
                workflow_kinds=(WorkflowKind.W2,),
                passages=(p0, p1),
            ),
        ),
    )
    retriever = DeterministicBM25Retriever(corpus)
    cfg = build_p1a_single_residency_config()
    cals = load_quality_calibrations(_STAGE6B1_CAL_PATH)
    cost_model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=cals,
        policy=CostPolicy(
            recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
            beta_penalty_z=0.0,
            allow_within_ctx_prompt_fallback=True,
        ),
    )

    def _run_with_step1_text(answer_body: str) -> dict[str, object]:
        exec_mock = MockExecutor(
            step_specs={
                "answer_with_citations": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["doc_causal#p0"],
                            "answer": answer_body,
                            "claimed_numbers": ["14"],
                        }
                    )
                ),
                "structured_summary": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["doc_causal#p0"],
                            "summary": "Archive lockers hold items for 14 days for researchers.",
                            "key_points": ["Hold duration is 14 days for active researchers."],
                        }
                    )
                ),
            }
        )
        state, summary = execute_workflow(
            workflow_kind=WorkflowKind.W2,
            run_id=f"causal-{len(answer_body)}",
            query="How long do archive lockers hold items for researchers?",
            config=cfg,
            llm_executor=exec_mock,
            retriever=retriever,
            routing_strategy="F",
            router=AdaptiveRequestRouter(cost_model=cost_model),
        )
        assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
        return summary["cost_selections"][0]

    short_sel = _run_with_step1_text("Lockers hold items for 14 days.")
    long_sel = _run_with_step1_text(
        "Archive lockers hold items for 14 days for active researchers "
        "while visitors require an escort."
    )
    # Strategy F's upfront causal request cost selection must be bit-for-bit identical
    # regardless of what Step 1 will later generate.
    assert short_sel == long_sel
