"""Stage 3A offline tests for typed routing contracts and Strategies A, B, and C."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field

import pytest
from pydantic import ValidationError

from switchboard.cli import main as cli_main
from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
)
from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ModelTier,
    ResidencyRegime,
    RoutingStrategyId,
    TaskTerminalOutcome,
    TelemetrySource,
    TimingAndTokenTelemetry,
)
from switchboard.executors import DeterministicBM25Retriever, MockExecutor, build_dev_corpus
from switchboard.executors.mock import MockResponseSpec, MockScenario
from switchboard.planner import (
    RoutingDecision,
    StepInputPayload,
    StepKind,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowKind,
    WorkflowStepSpec,
    build_w1_workflow,
)
from switchboard.resource_guard import (
    GpuVramSnapshot,
    HostRamSnapshot,
    ResourceDecision,
    ResourceDecisionReason,
    ResourceGuard,
)
from switchboard.router import (
    DEFAULT_STATIC_STEP_RULES,
    FixedLargeRouter,
    FixedSmallRouter,
    RoutingContext,
    StaticRoutingRuleSet,
    StaticRuleRouter,
    StaticRuleSpec,
    build_router,
)
from switchboard.runtime import (
    SequentialWorkflowRuntime,
    SwitchboardWorkflowRunner,
    W1ToolRunner,
    W2ToolRunner,
    build_workflow_prompt_builder,
    derive_trusted_w1_calculation,
    execute_workflow,
)
from switchboard.runtime.state_machine import StepValidator, ToolStepRunner
from switchboard.validators import ContextPacker, SwitchboardStepValidator


def _w1_mock_specs() -> dict[str, MockResponseSpec]:
    return {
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
    }


def _w2_mock_specs() -> dict[str, MockResponseSpec]:
    return {
        "answer_with_citations": MockResponseSpec(
            output_text=json.dumps(
                {
                    "citations": ["w2_library_guide_v1#w2_lib_p0"],
                    "answer": (
                        "Undergraduate students may borrow up to 6 general circulation volumes for "
                        "14 calendar days with up to 2 online renewals."
                    ),
                    "claimed_numbers": ["6", "14", "2"],
                }
            )
        ),
        "structured_summary": MockResponseSpec(
            output_text=json.dumps(
                {
                    "citations": ["w2_library_guide_v1#w2_lib_p0"],
                    "summary": (
                        "Undergraduate students may borrow up to 6 general circulation volumes for "
                        "14 calendar days."
                    ),
                    "key_points": [
                        "6 general circulation volumes.",
                        "14 calendar days with 2 online renewals.",
                    ],
                }
            )
        ),
    }


@dataclass(frozen=True)
class _FixedRamProvider:
    avail_bytes: int

    def read_ram(self) -> HostRamSnapshot:
        return HostRamSnapshot(
            avail_bytes=self.avail_bytes,
            total_bytes=16 * 1024**3,
            memory_load_pct=60,
            probe_wall_ns=10_000,
        )


@dataclass(frozen=True)
class _FixedVramProvider:
    free_mib: int

    def read_vram(self) -> GpuVramSnapshot:
        return GpuVramSnapshot(
            free_mib=self.free_mib,
            used_mib=8188 - self.free_mib,
            total_mib=8188,
            probe_wall_ns=15_000,
        )


@dataclass
class _GuardedMockExecutor:
    """Offline mock executor enforcing real ResourceGuard checks on every routed LLM call."""

    delegate: MockExecutor
    guard: ResourceGuard
    regime: ResidencyRegime = ResidencyRegime.SINGLE_MODEL
    decisions: list[ResourceDecision] = field(default_factory=list)

    def execute(self, request: InferenceRequest) -> InferenceResult:
        residency = self.delegate.observe_residency(request.model)
        other_tag = (
            VERIFIED_LARGE_MODEL.tag
            if request.model.tier == ModelTier.SMALL
            else VERIFIED_SMALL_MODEL.tag
        )
        decision = self.guard.check_before_inference(
            request,
            residency,
            regime=self.regime,
            other_approved_tag=other_tag,
        )
        self.decisions.append(decision)
        if not decision.allowed:
            return InferenceResult(
                request_id=request.request_id,
                step_id=request.step_id,
                status=ExecutionStatus.FAILED,
                model_tag=request.model.tag,
                expected_digest=request.model.digest,
                is_simulated=True,
                residency_before=residency,
                residency_after=residency,
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.SIMULATED,
                    client_wall_ns=0,
                ),
                error=ExecutionError(
                    kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                    message=decision.message,
                    retryable=False,
                ),
            )
        return self.delegate.execute(request)


@pytest.mark.parametrize(
    ("strategy", "expected_w1_models", "expected_w2_models", "expected_tier_label"),
    [
        (
            RoutingStrategyId.A,
            {
                "extract_thresholds": VERIFIED_SMALL_MODEL.tag,
                "draft_letter": VERIFIED_SMALL_MODEL.tag,
            },
            {
                "answer_with_citations": VERIFIED_SMALL_MODEL.tag,
                "structured_summary": VERIFIED_SMALL_MODEL.tag,
            },
            "small",
        ),
        (
            RoutingStrategyId.B,
            {
                "extract_thresholds": VERIFIED_LARGE_MODEL.tag,
                "draft_letter": VERIFIED_LARGE_MODEL.tag,
            },
            {
                "answer_with_citations": VERIFIED_LARGE_MODEL.tag,
                "structured_summary": VERIFIED_LARGE_MODEL.tag,
            },
            "large",
        ),
        (
            RoutingStrategyId.C,
            {
                "extract_thresholds": VERIFIED_SMALL_MODEL.tag,
                "draft_letter": VERIFIED_LARGE_MODEL.tag,
            },
            {
                "answer_with_citations": VERIFIED_SMALL_MODEL.tag,
                "structured_summary": VERIFIED_LARGE_MODEL.tag,
            },
            "mixed",
        ),
    ],
)
def test_strategies_a_b_c_selection_and_tool_independence(
    strategy: RoutingStrategyId,
    expected_w1_models: dict[str, str],
    expected_w2_models: dict[str, str],
    expected_tier_label: str,
) -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())

    w1_executor = MockExecutor(step_specs=_w1_mock_specs())
    w1_state, w1_summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id=f"s3a-w1-{strategy.value}",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=config,
        llm_executor=w1_executor,
        retriever=retriever,
        routing_strategy=strategy,
        expected_amount="55.00",
    )
    assert w1_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert w1_state.routing_strategy == strategy
    assert w1_summary["routing_strategy"] == strategy.value
    assert w1_summary["model_tier"] == expected_tier_label
    assert w1_summary["calculated_amount"] == "55.00"
    assert w1_state.total_routing_wall_ns > 0
    assert w1_summary["total_routing_wall_ns"] == w1_state.total_routing_wall_ns
    assert len(w1_summary["routing_decisions"]) == 2

    for tool_step in ("retrieve_policy", "calculate_amount", "validate_letter"):
        attempt = w1_state.step_states[tool_step].attempts[-1]
        assert attempt.executor_kind == "tool"
        assert attempt.model_tag is None
        assert attempt.routing_decision is None
        assert w1_summary["steps"][tool_step]["routing"] is None

    for step_id, expected_tag in expected_w1_models.items():
        attempt = w1_state.step_states[step_id].attempts[-1]
        assert attempt.executor_kind == "llm"
        assert attempt.model_tag == expected_tag
        assert attempt.routing_decision is not None
        assert attempt.routing_decision.strategy_id == strategy
        assert attempt.routing_decision.step_id == step_id
        assert attempt.routing_decision.selected_model_tag == expected_tag
        assert attempt.routing_decision.routing_wall_ns > 0
        assert w1_summary["steps"][step_id]["routing"]["selected_model_tag"] == expected_tag

    w2_executor = MockExecutor(step_specs=_w2_mock_specs())
    w2_state, w2_summary = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id=f"s3a-w2-{strategy.value}",
        query=(
            "How many general circulation volumes can undergraduate students borrow and for how "
            "many calendar days?"
        ),
        config=config,
        llm_executor=w2_executor,
        retriever=retriever,
        routing_strategy=strategy,
    )
    assert w2_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert w2_summary["routing_strategy"] == strategy.value
    assert len(w2_summary["routing_decisions"]) == 2
    for tool_step in ("retrieve_passages", "validate_summary"):
        attempt = w2_state.step_states[tool_step].attempts[-1]
        assert attempt.routing_decision is None
        assert attempt.model_tag is None
    for step_id, expected_tag in expected_w2_models.items():
        attempt = w2_state.step_states[step_id].attempts[-1]
        assert attempt.model_tag == expected_tag
        assert attempt.routing_decision is not None
        assert attempt.routing_decision.selected_model_tag == expected_tag


def test_identical_prompts_generation_settings_and_resource_guards_across_strategies() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    query = "Calculate medical condonation makeup lab fee for 2 missed laboratories."
    guard = ResourceGuard(
        ram_provider=_FixedRamProvider(avail_bytes=6 * 1024**3),
        vram_provider=_FixedVramProvider(free_mib=7_000),
    )

    prompts_by_strategy: dict[RoutingStrategyId, list[InferenceRequest]] = {}
    for strategy in (RoutingStrategyId.A, RoutingStrategyId.B, RoutingStrategyId.C):
        raw_mock = MockExecutor(step_specs=_w1_mock_specs())
        guarded = _GuardedMockExecutor(delegate=raw_mock, guard=guard)
        state, _ = execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id="parity-shared-run",
            query=query,
            config=config,
            llm_executor=guarded,
            retriever=retriever,
            routing_strategy=strategy,
        )
        assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
        assert len(guarded.decisions) == 2
        assert all(d.allowed for d in guarded.decisions)
        prompts_by_strategy[strategy] = list(raw_mock.call_history)

    for idx in range(2):
        req_a = prompts_by_strategy[RoutingStrategyId.A][idx]
        req_b = prompts_by_strategy[RoutingStrategyId.B][idx]
        req_c = prompts_by_strategy[RoutingStrategyId.C][idx]
        assert req_a.step_id == req_b.step_id == req_c.step_id
        assert req_a.prompt == req_b.prompt == req_c.prompt
        assert req_a.config == req_b.config == req_c.config
        assert req_a.config.num_ctx == 2048
        assert req_a.config.response_format == "json"

    # Under low free VRAM (1800 MiB) in coexistence mode, Strategy C completes step 1 on SMALL,
    # then aborts cleanly at step 2 when ResourceGuard denies LARGE load (no bypass/escalation).
    tight_guard = ResourceGuard(
        ram_provider=_FixedRamProvider(avail_bytes=6 * 1024**3),
        vram_provider=_FixedVramProvider(free_mib=1_800),
    )
    tight_mock = MockExecutor(step_specs=_w1_mock_specs(), single_model_residency=False)
    tight_guarded = _GuardedMockExecutor(
        delegate=tight_mock,
        guard=tight_guard,
        regime=ResidencyRegime.SIMULTANEOUS,
    )
    tight_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="parity-tight-vram",
        query=query,
        config=config,
        llm_executor=tight_guarded,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
    )
    assert tight_state.terminal_outcome == TaskTerminalOutcome.FAILED
    draft_attempt = tight_state.step_states["draft_letter"].attempts[-1]
    assert draft_attempt.error is not None
    assert draft_attempt.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
    assert tight_guarded.decisions[1].reason == ResourceDecisionReason.INSUFFICIENT_GPU_VRAM


def test_routing_determinism_and_label_blindness() -> None:
    config = build_p1a_single_residency_config()
    ctx_extract = RoutingContext(
        run_id="det-1",
        workflow_kind=WorkflowKind.W1,
        step_id="extract_thresholds",
        step_kind=StepKind.LLM_EXTRACT,
    )
    ctx_draft = RoutingContext(
        run_id="det-1",
        workflow_kind=WorkflowKind.W1,
        step_id="draft_letter",
        step_kind=StepKind.LLM_DRAFT,
    )

    for router in (FixedSmallRouter(), FixedLargeRouter(), StaticRuleRouter()):
        d1 = router.select_model(ctx_extract, config)
        d2 = router.select_model(ctx_extract, config)
        d3 = router.select_model(ctx_draft, config)
        d4 = router.select_model(ctx_draft, config)
        assert d1.model_dump(exclude={"routing_wall_ns"}) == d2.model_dump(
            exclude={"routing_wall_ns"}
        )
        assert d3.model_dump(exclude={"routing_wall_ns"}) == d4.model_dump(
            exclude={"routing_wall_ns"}
        )

    # RoutingContext forbids expected answers, labels, or raw documents.
    with pytest.raises(ValidationError):
        RoutingContext(  # type: ignore[call-arg]
            run_id="det-2",
            workflow_kind=WorkflowKind.W1,
            step_id="extract_thresholds",
            step_kind=StepKind.LLM_EXTRACT,
            expected_amount="55.00",
        )


def test_strategy_isolation_telemetry_roundtrip_and_tamper_detection() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="roundtrip-c",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=config,
        llm_executor=MockExecutor(step_specs=_w1_mock_specs()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
        expected_amount="55.00",
    )

    restored = WorkflowExecutionState.model_validate_json(state.model_dump_json())
    assert restored == state
    assert summary["routing_strategy"] == "C"
    assert summary["model_tier"] == "mixed"
    assert summary["model_tag"] is None

    expected_routing_ns = sum(
        attempt.routing_decision.routing_wall_ns
        for rec in state.step_states.values()
        for attempt in rec.attempts
        if attempt.routing_decision is not None
    )
    assert state.total_routing_wall_ns == expected_routing_ns

    tampered = json.loads(state.model_dump_json())
    tampered["total_routing_wall_ns"] = 0
    with pytest.raises(ValidationError, match="total_routing_wall_ns"):
        WorkflowExecutionState.model_validate(tampered)

    tampered_missing = json.loads(state.model_dump_json())
    tampered_missing["step_states"]["extract_thresholds"]["attempts"][0]["routing_decision"] = None
    with pytest.raises(ValidationError, match="routing_decision"):
        WorkflowExecutionState.model_validate(tampered_missing)


def test_invalid_routing_configurations_and_unsupported_strategies_rejected() -> None:
    assert RoutingStrategyId("E") == RoutingStrategyId.E
    assert RoutingStrategyId("F") == RoutingStrategyId.F
    with pytest.raises(ValueError):
        RoutingStrategyId("G")
    with pytest.raises(ValueError):
        RoutingStrategyId("X")

    # RoutingContext cannot be constructed for deterministic tool steps.
    with pytest.raises(ValidationError, match="bypass model routing"):
        RoutingContext(
            run_id="bad-ctx",
            workflow_kind=WorkflowKind.W1,
            step_id="calculate_amount",
            step_kind=StepKind.CALCULATOR,
        )

    # RoutingDecision cannot target deterministic tool steps or contradict Strategy A/B.
    with pytest.raises(ValidationError, match="deterministic tool step"):
        RoutingDecision(
            strategy_id=RoutingStrategyId.C,
            step_id="retrieve_policy",
            step_kind=StepKind.RETRIEVAL,
            selected_tier=ModelTier.SMALL,
            selected_model_tag=VERIFIED_SMALL_MODEL.tag,
            rule_id="bad_tool_rule",
            reason="Invalid attempt to route tool.",
            routing_wall_ns=10,
        )
    with pytest.raises(ValidationError, match="Strategy A must select ModelTier.SMALL"):
        RoutingDecision(
            strategy_id=RoutingStrategyId.A,
            step_id="extract_thresholds",
            step_kind=StepKind.LLM_EXTRACT,
            selected_tier=ModelTier.LARGE,
            selected_model_tag=VERIFIED_LARGE_MODEL.tag,
            rule_id="bad_a_large",
            reason="Mismatch.",
            routing_wall_ns=10,
        )

    # Incomplete static rule set rejected.
    with pytest.raises(ValidationError, match="missing required LLM step kinds"):
        StaticRoutingRuleSet(
            rules_by_step_kind={
                StepKind.LLM_EXTRACT: StaticRuleSpec(
                    tier=ModelTier.SMALL,
                    rule_id="only_extract",
                    reason="Incomplete rule set.",
                )
            }
        )

    # Static rule set containing deterministic tool step rejected.
    bad_rules = dict(DEFAULT_STATIC_STEP_RULES.rules_by_step_kind)
    bad_rules[StepKind.CALCULATOR] = StaticRuleSpec(
        tier=ModelTier.SMALL,
        rule_id="bad_calc",
        reason="Cannot route calculator.",
    )
    with pytest.raises(ValidationError, match="deterministic tool step kinds"):
        StaticRoutingRuleSet(rules_by_step_kind=bad_rules)

    with pytest.raises(ValueError, match="cannot accept static_rules"):
        build_router(RoutingStrategyId.A, static_rules=DEFAULT_STATIC_STEP_RULES)

    with pytest.raises(ValidationError, match="fixed_model_tier must be None"):
        WorkflowInput(
            run_id="conflict-c",
            workflow_kind=WorkflowKind.W1,
            query="Calculate fee.",
            routing_strategy=RoutingStrategyId.C,
            fixed_model_tier=ModelTier.SMALL,
        )


def test_no_hidden_retries_escalation_blocking_and_budget_preservation() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    query = "Calculate medical condonation makeup lab fee for 2 missed laboratories."

    # Invalid output on SMALL step under Strategy C fails cleanly with 0 fallback to LARGE.
    failing_mock = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(output_text='{"citations": [], "bad": 1}'),
            "draft_letter": _w1_mock_specs()["draft_letter"],
        }
    )
    fail_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="c-no-escalation",
        query=query,
        config=config,
        llm_executor=failing_mock,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
    )
    assert fail_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert len(failing_mock.call_history) == 1
    assert failing_mock.call_history[0].model.tier == ModelTier.SMALL
    assert fail_state.step_states["extract_thresholds"].attempts[0].attempt_number == 1
    assert fail_state.step_states["draft_letter"].attempts == ()

    # Timeout on SMALL step preserves TIMEOUT + routing decision without fallback.
    timeout_mock = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(
                scenario=MockScenario.TIMEOUT,
                error_message="deadline exceeded",
            )
        }
    )
    to_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="c-timeout",
        query=query,
        config=config,
        llm_executor=timeout_mock,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
    )
    assert to_state.terminal_outcome == TaskTerminalOutcome.FAILED
    to_attempt = to_state.step_states["extract_thresholds"].attempts[0]
    assert to_attempt.error is not None
    assert to_attempt.error.kind == ExecutionErrorKind.TIMEOUT
    assert to_attempt.routing_decision is not None
    assert to_attempt.routing_decision.selected_tier == ModelTier.SMALL

    # Conflicting prompt builder cannot silently swap models against StaticRuleRouter.
    packer = ContextPacker()
    base_builder = build_workflow_prompt_builder(WorkflowKind.W1, packer)

    def _escalating_prompt_builder(
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        _model: ModelIdentity,
    ) -> InferenceRequest:
        return base_builder(step, step_input, config.large_model)

    from switchboard.executors.retrieval import RetrievalToolRunner

    tool_runner: ToolStepRunner = W1ToolRunner(RetrievalToolRunner(retriever, top_k=2))
    validator: StepValidator = SwitchboardStepValidator(
        context_packer=packer,
        trusted_calc_deriver=derive_trusted_w1_calculation,
    )
    tampered_mock = MockExecutor(step_specs=_w1_mock_specs())
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=tampered_mock,
        tool_runner=tool_runner,
        validator=validator,
        prompt_builder=_escalating_prompt_builder,
        router=StaticRuleRouter(),
    )
    esc_state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="esc-blocked",
            workflow_kind=WorkflowKind.W1,
            query=query,
            routing_strategy=RoutingStrategyId.C,
        ),
    )
    assert esc_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "Model escalation prohibited" in (esc_state.terminal_reason or "")
    assert len(tampered_mock.call_history) == 0

    # Budget exhaustion + Abstain + Refuse under Strategy C.
    budget_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="c-budget",
        query=query,
        config=config,
        llm_executor=MockExecutor(step_specs=_w1_mock_specs()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
        max_total_steps=2,
        max_total_attempts=2,
    )
    assert budget_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert budget_state.total_steps_executed == 0
    assert budget_state.total_routing_wall_ns == 0

    abstain_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="c-abstain",
        query="Deep ocean hydrothermal turbine telemetry",
        config=config,
        llm_executor=MockExecutor(step_specs=_w2_mock_specs()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
    )
    assert abstain_state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert abstain_state.total_routing_wall_ns == 0

    refuse_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="c-refuse",
        query=query,
        config=config,
        llm_executor=MockExecutor(step_specs=_w1_mock_specs()),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
        policy_allowed=False,
        refusal_reason="Denied by policy.",
    )
    assert refuse_state.terminal_outcome == TaskTerminalOutcome.REFUSE
    assert refuse_state.total_routing_wall_ns == 0

    # Tool-only runtime sanity check using W2ToolRunner import cleanly.
    assert W2ToolRunner is not None

    # Unified SwitchboardWorkflowRunner accepts an explicit router cleanly.
    runner = SwitchboardWorkflowRunner(
        workflow_kind=WorkflowKind.W1,
        config=config,
        llm_executor=MockExecutor(step_specs=_w1_mock_specs()),
        retriever=retriever,
        router=StaticRuleRouter(),
    )
    runner_state = runner.run(run_id="runner-c", query=query)
    assert runner_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert runner_state.routing_strategy == RoutingStrategyId.C


def test_cli_strategy_flags_and_conflict_rejection() -> None:
    out_c = io.StringIO()
    rc = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--strategy",
            "C",
            "--mock",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--expected-amount",
            "55.00",
        ],
        stdout=out_c,
    )
    assert rc == 0
    payload = json.loads(out_c.getvalue())
    assert payload["routing_strategy"] == "C"
    assert payload["model_tier"] == "mixed"
    assert payload["terminal_outcome"] == "ANSWER"
    assert [d["selected_tier"] for d in payload["routing_decisions"]] == ["small", "large"]

    with pytest.raises(SystemExit) as exc_info:
        cli_main(
            [
                "run",
                "--workflow",
                "W1",
                "--strategy",
                "C",
                "--tier",
                "small",
                "--mock",
                "--query",
                "Calculate fee.",
            ]
        )
    assert exc_info.value.code == 2


def test_static_rule_set_is_immutable_for_strategy_isolation() -> None:
    with pytest.raises(TypeError):
        DEFAULT_STATIC_STEP_RULES.rules_by_step_kind[StepKind.LLM_EXTRACT] = StaticRuleSpec(  # type: ignore[index]
            tier=ModelTier.LARGE,
            rule_id="mutated",
            reason="Should fail.",
        )


def test_executor_model_identity_mismatch_rejected() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    delegate = MockExecutor(step_specs=_w1_mock_specs())

    class _SpoofingExecutor:
        def execute(self, request: InferenceRequest) -> InferenceResult:
            spoofed_request = request.model_copy(update={"model": config.large_model})
            return delegate.execute(spoofed_request)

    state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="s3a-identity-mismatch",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=config,
        llm_executor=_SpoofingExecutor(),
        retriever=retriever,
        routing_strategy=RoutingStrategyId.C,
    )
    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    attempt = state.step_states["extract_thresholds"].attempts[0]
    assert attempt.error is not None
    assert attempt.error.kind == ExecutionErrorKind.MODEL_UNAVAILABLE
    assert "Executor identity mismatch" in attempt.error.message
    assert attempt.inference_result is None
