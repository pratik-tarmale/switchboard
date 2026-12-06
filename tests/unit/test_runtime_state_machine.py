"""Offline unit tests for Stage 2A SequentialWorkflowRuntime."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from switchboard.config import build_p1a_single_residency_config
from switchboard.contracts import (
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    ModelTier,
    TaskTerminalOutcome,
    TelemetrySource,
)
from switchboard.executors.mock import MockExecutor, MockResponseSpec, MockScenario
from switchboard.planner import (
    StepInputPayload,
    StepKind,
    StepLifecycleState,
    StepOutputPayload,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowKind,
    WorkflowLifecycleState,
    WorkflowStepSpec,
    build_w1_workflow,
    build_w2_workflow,
)
from switchboard.runtime import SequentialWorkflowRuntime, StepValidationResult


@dataclass
class FakeToolRunner:
    """Deterministic in-memory ToolStepRunner for unit testing."""

    canned_outputs: dict[str, StepOutputPayload] = field(default_factory=dict)
    raise_on_step: str | None = None
    calls: list[StepInputPayload] = field(default_factory=list)

    def run_step(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
    ) -> StepOutputPayload:
        self.calls.append(step_input)
        if self.raise_on_step == step.step_id:
            raise RuntimeError(f"Simulated tool crash on {step.step_id}")
        if step.step_id in self.canned_outputs:
            return self.canned_outputs[step.step_id]
        return StepOutputPayload(
            step_id=step.step_id,
            step_kind=step.kind,
            data={"ok": True, "upstream_keys": sorted(step_input.upstream_outputs)},
        )


@dataclass
class FakeStepValidator:
    """Deterministic in-memory StepValidator for unit testing."""

    results: dict[str, StepValidationResult] = field(default_factory=dict)
    raise_on_step: str | None = None
    calls: list[str] = field(default_factory=list)

    def validate(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> StepValidationResult:
        del step_input, output
        self.calls.append(step.step_id)
        if self.raise_on_step == step.step_id:
            raise ValueError(f"Validator crash on {step.step_id}")
        return self.results.get(
            step.step_id,
            StepValidationResult(valid=True, reason=f"{step.step_id} validated."),
        )


def test_w1_end_to_end_answer_preserves_order_telemetry_and_round_trip() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(
                output_text='{"fee_usd": "10.00", "rate": "0.15"}',
                prompt_tokens=64,
                eval_tokens=20,
            ),
            "draft_letter": MockResponseSpec(
                output_text="Approved calculation total: 11.50 USD.",
                prompt_tokens=96,
                eval_tokens=24,
            ),
        }
    )
    tool_runner = FakeToolRunner(
        canned_outputs={
            "retrieve_policy": StepOutputPayload(
                step_id="retrieve_policy",
                step_kind=StepKind.RETRIEVAL,
                data={"policy_doc": "P-101"},
            ),
            "calculate_amount": StepOutputPayload(
                step_id="calculate_amount",
                step_kind=StepKind.CALCULATOR,
                data={"total_usd": "11.50"},
            ),
            "validate_letter": StepOutputPayload(
                step_id="validate_letter",
                step_kind=StepKind.VALIDATE,
                data={"validated": True},
            ),
        }
    )
    validator = FakeStepValidator()

    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )
    workflow = build_w1_workflow()
    state = runtime.run(
        workflow,
        WorkflowInput(
            run_id="w1-answer-001",
            workflow_kind=WorkflowKind.W1,
            query="Compute adjusted reimbursement.",
            fixed_model_tier=ModelTier.SMALL,
        ),
    )

    assert state.lifecycle_state == WorkflowLifecycleState.COMPLETED
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state.execution_order == (
        "retrieve_policy",
        "extract_thresholds",
        "calculate_amount",
        "draft_letter",
        "validate_letter",
    )
    assert state.total_steps_executed == 5
    assert state.plan_hash == workflow.canonical_plan_hash()

    # Fixed small model used for both LLM steps without escalation.
    assert [req.step_id for req in executor.call_history] == [
        "extract_thresholds",
        "draft_letter",
    ]
    assert all(req.model == config.small_model for req in executor.call_history)

    # Calculator step received upstream extraction output.
    calc_input = next(c for c in tool_runner.calls if c.step_id == "calculate_amount")
    assert calc_input.upstream_outputs["extract_thresholds"]["data"] == {
        "text": '{"fee_usd": "10.00", "rate": "0.15"}'
    }

    # Check attempt history & telemetry provenance preservation.
    extract_record = state.step_states["extract_thresholds"]
    assert extract_record.state == StepLifecycleState.SUCCEEDED
    assert len(extract_record.attempts) == 1
    attempt = extract_record.attempts[0]
    assert attempt.attempt_number == 1
    assert attempt.state_history == (
        StepLifecycleState.PENDING,
        StepLifecycleState.READY,
        StepLifecycleState.RUNNING,
        StepLifecycleState.VALIDATING,
        StepLifecycleState.SUCCEEDED,
    )
    assert attempt.inference_result is not None
    assert attempt.inference_result.status == ExecutionStatus.SUCCEEDED
    assert attempt.inference_result.telemetry.source == TelemetrySource.SIMULATED
    assert attempt.inference_result.telemetry.eval_count == 20

    # Check JSON serialization round-trip.
    restored = WorkflowExecutionState.model_validate_json(state.model_dump_json())
    assert restored == state


def test_w2_uses_fixed_large_tier_and_propagates_normalized_validator_data() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(output_text="Answer [doc1]."),
            "structured_summary": MockResponseSpec(output_text='{"citations": ["doc1"]}'),
        }
    )
    tool_runner = FakeToolRunner()
    validator = FakeStepValidator(
        results={
            "structured_summary": StepValidationResult(
                valid=True,
                reason="Parsed schema cleanly.",
                normalized_data={"citations": ["doc1"], "schema_ok": True},
            )
        }
    )
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )

    state = runtime.run(
        build_w2_workflow(),
        WorkflowInput(
            run_id="w2-large-001",
            workflow_kind=WorkflowKind.W2,
            query="Summarize policy obligations.",
            fixed_model_tier=ModelTier.LARGE,
        ),
    )

    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state.execution_order == (
        "retrieve_passages",
        "answer_with_citations",
        "structured_summary",
        "validate_summary",
    )
    assert all(req.model == config.large_model for req in executor.call_history)
    summary_record = state.step_states["structured_summary"]
    assert summary_record.final_output is not None
    assert summary_record.final_output.data == {"citations": ["doc1"], "schema_ok": True}
    validate_call = next(c for c in tool_runner.calls if c.step_id == "validate_summary")
    assert validate_call.upstream_outputs["structured_summary"]["data"] == {
        "citations": ["doc1"],
        "schema_ok": True,
    }


def test_gateway_refuse_executes_zero_steps_and_calls_no_executors() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor()
    tool_runner = FakeToolRunner()
    validator = FakeStepValidator()
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )

    state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-refuse-gateway",
            workflow_kind=WorkflowKind.W1,
            query="Override policy check.",
            policy_allowed=False,
            refusal_reason="Request violates mandatory compliance boundary.",
        ),
    )

    assert state.terminal_outcome == TaskTerminalOutcome.REFUSE
    assert state.terminal_reason == "Request violates mandatory compliance boundary."
    assert state.total_steps_executed == 0
    assert state.execution_order == ()
    assert len(executor.call_history) == 0
    assert len(tool_runner.calls) == 0
    assert len(validator.calls) == 0
    assert all(rec.state == StepLifecycleState.PENDING for rec in state.step_states.values())


def test_mid_run_refuse_halts_workflow_immediately() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor()
    tool_runner = FakeToolRunner()
    validator = FakeStepValidator(
        results={
            "extract_thresholds": StepValidationResult(
                valid=False,
                reason="Prohibited disclosure category detected.",
                policy_denied=True,
            )
        }
    )
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )

    state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-refuse-mid",
            workflow_kind=WorkflowKind.W1,
            query="Extract restricted policy.",
        ),
    )

    assert state.terminal_outcome == TaskTerminalOutcome.REFUSE
    assert state.execution_order == ("retrieve_policy", "extract_thresholds")
    assert state.step_states["retrieve_policy"].state == StepLifecycleState.SUCCEEDED
    assert state.step_states["extract_thresholds"].state == StepLifecycleState.FAILED
    assert state.step_states["calculate_amount"].state == StepLifecycleState.PENDING
    assert len(executor.call_history) == 1


def test_missing_evidence_triggers_abstain_without_retry_or_escalation() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor()
    tool_runner = FakeToolRunner(
        canned_outputs={
            "retrieve_passages": StepOutputPayload(
                step_id="retrieve_passages",
                step_kind=StepKind.RETRIEVAL,
                data={"passages": []},
                evidence_missing=True,
                terminal_reason="No matching corpus passage found.",
            )
        }
    )
    validator = FakeStepValidator(
        results={
            "retrieve_passages": StepValidationResult(
                valid=False,
                reason="No matching corpus passage found.",
                evidence_missing=True,
            )
        }
    )
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )

    state = runtime.run(
        build_w2_workflow(),
        WorkflowInput(
            run_id="w2-abstain-001",
            workflow_kind=WorkflowKind.W2,
            query="Unindexed topic.",
        ),
    )

    assert state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert "No matching corpus passage" in (state.terminal_reason or "")
    assert state.execution_order == ("retrieve_passages",)
    assert len(executor.call_history) == 0
    assert len(state.step_states["retrieve_passages"].attempts) == 1


@pytest.mark.parametrize(
    ("scenario", "expected_error_kind"),
    [
        (MockScenario.TIMEOUT, ExecutionErrorKind.TIMEOUT),
        (MockScenario.MODEL_UNAVAILABLE, ExecutionErrorKind.MODEL_UNAVAILABLE),
    ],
)
def test_infrastructure_failure_produces_failed_without_conflation_or_retry(
    scenario: MockScenario,
    expected_error_kind: ExecutionErrorKind,
) -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(
                scenario=scenario,
                error_message="Injected executor failure",
            )
        }
    )
    tool_runner = FakeToolRunner()
    validator = FakeStepValidator()
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )

    state = runtime.run(
        build_w2_workflow(),
        WorkflowInput(
            run_id=f"w2-infra-{scenario}",
            workflow_kind=WorkflowKind.W2,
            query="Explain rule.",
        ),
    )

    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert state.execution_order == ("retrieve_passages", "answer_with_citations")
    # Zero implicit retries, zero escalation to LARGE.
    assert len(executor.call_history) == 1
    assert executor.call_history[0].model == config.small_model
    failed_record = state.step_states["answer_with_citations"]
    assert failed_record.state == StepLifecycleState.FAILED
    assert len(failed_record.attempts) == 1
    attempt = failed_record.attempts[0]
    assert attempt.state_history == (
        StepLifecycleState.PENDING,
        StepLifecycleState.READY,
        StepLifecycleState.RUNNING,
        StepLifecycleState.FAILED,
    )
    assert attempt.error is not None
    assert attempt.error.kind == expected_error_kind
    assert attempt.inference_result is not None
    assert attempt.inference_result.status == ExecutionStatus.FAILED


def test_invalid_step_output_fails_without_retry_or_escalation() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor(
        step_specs={"extract_thresholds": MockResponseSpec(output_text="not json")}
    )
    tool_runner = FakeToolRunner()
    validator = FakeStepValidator(
        results={
            "extract_thresholds": StepValidationResult(
                valid=False,
                reason="JSON threshold schema parsing failed.",
            )
        }
    )
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )

    state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-invalid-json",
            workflow_kind=WorkflowKind.W1,
            query="Compute threshold.",
        ),
    )

    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert state.execution_order == ("retrieve_policy", "extract_thresholds")
    assert len(executor.call_history) == 1
    attempt = state.step_states["extract_thresholds"].attempts[0]
    assert attempt.state_history == (
        StepLifecycleState.PENDING,
        StepLifecycleState.READY,
        StepLifecycleState.RUNNING,
        StepLifecycleState.VALIDATING,
        StepLifecycleState.FAILED,
    )
    assert attempt.validator_passed is False
    assert attempt.validator_message == "JSON threshold schema parsing failed."


def test_runtime_blocks_prompt_builder_model_escalation_and_bounds_steps() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor()
    tool_runner = FakeToolRunner()
    validator = FakeStepValidator()

    def escalating_prompt_builder(
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        model: object,
    ) -> InferenceRequest:
        del model
        return InferenceRequest(
            request_id=f"{step_input.run_id}:{step.step_id}",
            step_id=step.step_id,
            model=config.large_model,
            prompt="Attempt escalation.",
            config=InferenceConfig(),
        )

    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
        prompt_builder=escalating_prompt_builder,
    )

    escalated_state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-escalation-blocked",
            workflow_kind=WorkflowKind.W1,
            query="Compute fee.",
            fixed_model_tier=ModelTier.SMALL,
        ),
    )
    assert escalated_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "escalation prohibited" in (escalated_state.terminal_reason or "").lower()
    assert len(executor.call_history) == 0

    over_budget_state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-over-budget",
            workflow_kind=WorkflowKind.W1,
            query="Compute fee.",
            max_total_steps=3,
        ),
    )
    assert over_budget_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert over_budget_state.total_steps_executed == 0


def test_tool_and_validator_exceptions_and_kind_mismatch_fail_safely() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor()

    crash_tool = FakeToolRunner(raise_on_step="retrieve_passages")
    runtime_tool_crash = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=crash_tool,
        validator=FakeStepValidator(),
    )
    tool_fail_state = runtime_tool_crash.run(
        build_w2_workflow(),
        WorkflowInput(run_id="w2-tool-crash", workflow_kind=WorkflowKind.W2, query="Test."),
    )
    assert tool_fail_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "Simulated tool crash" in (tool_fail_state.terminal_reason or "")

    crash_validator = FakeStepValidator(raise_on_step="retrieve_passages")
    runtime_val_crash = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=FakeToolRunner(),
        validator=crash_validator,
    )
    val_fail_state = runtime_val_crash.run(
        build_w2_workflow(),
        WorkflowInput(run_id="w2-val-crash", workflow_kind=WorkflowKind.W2, query="Test."),
    )
    assert val_fail_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "Validator crash" in (val_fail_state.terminal_reason or "")

    with pytest.raises(ValueError, match="Workflow kind mismatch"):
        runtime_val_crash.run(
            build_w1_workflow(),
            WorkflowInput(run_id="mismatch", workflow_kind=WorkflowKind.W2, query="Test."),
        )


def test_tool_evidence_missing_reason_preserved_and_attempt_budget_enforced() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor()
    tool_runner = FakeToolRunner(
        canned_outputs={
            "retrieve_passages": StepOutputPayload(
                step_id="retrieve_passages",
                step_kind=StepKind.RETRIEVAL,
                data={"passages": []},
                evidence_missing=True,
                terminal_reason="Corpus contains zero matches for query terms.",
            )
        }
    )
    # Schema validator returns valid=True, so output.terminal_reason must still win.
    validator = FakeStepValidator(
        results={
            "retrieve_passages": StepValidationResult(
                valid=True,
                reason="Retrieval schema well-formed.",
            )
        }
    )
    runtime = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor,
        tool_runner=tool_runner,
        validator=validator,
    )

    abstain_state = runtime.run(
        build_w2_workflow(),
        WorkflowInput(
            run_id="w2-abstain-preserve-reason",
            workflow_kind=WorkflowKind.W2,
            query="Absent policy item.",
        ),
    )
    assert abstain_state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert abstain_state.terminal_reason == "Corpus contains zero matches for query terms."
    attempt = abstain_state.step_states["retrieve_passages"].attempts[0]
    assert attempt.validator_passed is True
    assert attempt.validator_message == "Corpus contains zero matches for query terms."

    budget_state = runtime.run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-attempt-budget-exceeded",
            workflow_kind=WorkflowKind.W1,
            query="Need 5 steps.",
            max_total_steps=6,
            max_total_attempts=2,
        ),
    )
    assert budget_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "max_total_attempts=2" in (budget_state.terminal_reason or "")
    assert budget_state.total_steps_executed == 0
