"""Offline unit tests for Stage 2A planner workflow contracts and DAG templates."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from switchboard.contracts import ModelTier, TaskTerminalOutcome
from switchboard.planner import (
    MAX_WORKFLOW_STEPS,
    StepAttemptRecord,
    StepExecutionRecord,
    StepKind,
    StepLifecycleState,
    StepOutputPayload,
    WorkflowDefinition,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowKind,
    WorkflowLifecycleState,
    WorkflowStepSpec,
    build_w1_workflow,
    build_w2_workflow,
    get_workflow_template,
    validate_step_transition,
)


def test_w1_and_w2_templates_are_valid_and_bounded() -> None:
    w1 = build_w1_workflow()
    w2 = build_w2_workflow()

    assert len(w1.steps) == 5 <= MAX_WORKFLOW_STEPS
    assert len(w2.steps) == 4 <= MAX_WORKFLOW_STEPS
    assert w1.topological_order() == (
        "retrieve_policy",
        "extract_thresholds",
        "calculate_amount",
        "draft_letter",
        "validate_letter",
    )
    assert w2.topological_order() == (
        "retrieve_passages",
        "answer_with_citations",
        "structured_summary",
        "validate_summary",
    )
    assert get_workflow_template(WorkflowKind.W1) == w1
    assert get_workflow_template(WorkflowKind.W2) == w2


def test_canonical_plan_hash_is_deterministic_and_sensitive_to_changes() -> None:
    w1_a = build_w1_workflow()
    w1_b = build_w1_workflow()
    assert w1_a.canonical_plan_hash() == w1_b.canonical_plan_hash()
    assert len(w1_a.canonical_plan_hash()) == 64

    w1_modified = WorkflowDefinition(
        workflow_kind=WorkflowKind.W1,
        template_version="v2",
        steps=w1_a.steps,
    )
    assert w1_modified.canonical_plan_hash() != w1_a.canonical_plan_hash()


def test_topological_order_respects_dependencies_when_declared_out_of_order() -> None:
    wf = WorkflowDefinition(
        workflow_kind=WorkflowKind.W2,
        steps=(
            WorkflowStepSpec(
                step_id="validate_step",
                kind=StepKind.VALIDATE,
                description="Validate answer.",
                depends_on=("summary_step",),
            ),
            WorkflowStepSpec(
                step_id="summary_step",
                kind=StepKind.LLM_SUMMARY,
                description="Summarize answer.",
                depends_on=("answer_step",),
            ),
            WorkflowStepSpec(
                step_id="answer_step",
                kind=StepKind.LLM_QA,
                description="Answer question.",
                depends_on=("retrieve_step",),
            ),
            WorkflowStepSpec(
                step_id="retrieve_step",
                kind=StepKind.RETRIEVAL,
                description="Retrieve evidence.",
            ),
        ),
    )
    assert wf.topological_order() == (
        "retrieve_step",
        "answer_step",
        "summary_step",
        "validate_step",
    )


@pytest.mark.parametrize(
    ("steps", "expected_error"),
    [
        (
            (
                WorkflowStepSpec(
                    step_id="dup_step",
                    kind=StepKind.RETRIEVAL,
                    description="First.",
                ),
                WorkflowStepSpec(
                    step_id="dup_step",
                    kind=StepKind.VALIDATE,
                    description="Second.",
                    depends_on=("dup_step",),
                ),
            ),
            "duplicate step_id",
        ),
        (
            (
                WorkflowStepSpec(
                    step_id="self_loop",
                    kind=StepKind.RETRIEVAL,
                    description="Loop.",
                    depends_on=("self_loop",),
                ),
            ),
            "cannot depend on itself",
        ),
        (
            (
                WorkflowStepSpec(
                    step_id="step_a",
                    kind=StepKind.RETRIEVAL,
                    description="Step A.",
                    depends_on=("missing_step",),
                ),
            ),
            "unknown step",
        ),
        (
            (
                WorkflowStepSpec(
                    step_id="step_a",
                    kind=StepKind.LLM_QA,
                    description="Cycle A.",
                    depends_on=("step_b",),
                ),
                WorkflowStepSpec(
                    step_id="step_b",
                    kind=StepKind.LLM_SUMMARY,
                    description="Cycle B.",
                    depends_on=("step_a",),
                ),
            ),
            "dependency cycle",
        ),
    ],
)
def test_workflow_definition_rejects_invalid_graphs(
    steps: tuple[WorkflowStepSpec, ...],
    expected_error: str,
) -> None:
    with pytest.raises(ValidationError, match=expected_error):
        WorkflowDefinition(workflow_kind=WorkflowKind.W2, steps=steps)


def test_workflow_definition_rejects_excess_steps_duplicate_deps_and_wrong_kind() -> None:
    seven_steps = tuple(
        WorkflowStepSpec(
            step_id=f"step_{i}",
            kind=StepKind.RETRIEVAL if i == 0 else StepKind.VALIDATE,
            description=f"Step {i}.",
            depends_on=() if i == 0 else (f"step_{i - 1}",),
        )
        for i in range(MAX_WORKFLOW_STEPS + 1)
    )
    with pytest.raises(ValidationError):
        WorkflowDefinition(workflow_kind=WorkflowKind.W2, steps=seven_steps)

    with pytest.raises(ValidationError, match="duplicate step IDs"):
        WorkflowStepSpec(
            step_id="step_a",
            kind=StepKind.VALIDATE,
            description="Dup dep.",
            depends_on=("dep_1", "dep_1"),
        )

    with pytest.raises(ValidationError, match="not allowed in W2"):
        WorkflowDefinition(
            workflow_kind=WorkflowKind.W2,
            steps=(
                WorkflowStepSpec(
                    step_id="calc_step",
                    kind=StepKind.CALCULATOR,
                    description="Wrong workflow kind for calculator.",
                ),
            ),
        )


def test_step_lifecycle_transitions_enforce_legal_paths_only() -> None:
    validate_step_transition(StepLifecycleState.PENDING, StepLifecycleState.READY)
    validate_step_transition(StepLifecycleState.READY, StepLifecycleState.RUNNING)
    validate_step_transition(StepLifecycleState.RUNNING, StepLifecycleState.VALIDATING)
    validate_step_transition(StepLifecycleState.VALIDATING, StepLifecycleState.SUCCEEDED)
    validate_step_transition(StepLifecycleState.VALIDATING, StepLifecycleState.RETRYABLE)
    validate_step_transition(StepLifecycleState.VALIDATING, StepLifecycleState.ESCALATION_PENDING)
    validate_step_transition(StepLifecycleState.RETRYABLE, StepLifecycleState.READY)
    validate_step_transition(StepLifecycleState.ESCALATION_PENDING, StepLifecycleState.READY)

    for current, target in (
        (StepLifecycleState.PENDING, StepLifecycleState.RUNNING),
        (StepLifecycleState.PENDING, StepLifecycleState.SUCCEEDED),
        (StepLifecycleState.READY, StepLifecycleState.SUCCEEDED),
        (StepLifecycleState.RUNNING, StepLifecycleState.SUCCEEDED),
        (StepLifecycleState.SUCCEEDED, StepLifecycleState.READY),
        (StepLifecycleState.FAILED, StepLifecycleState.READY),
    ):
        with pytest.raises(ValueError, match="illegal step transition"):
            validate_step_transition(current, target)


def test_workflow_input_and_execution_records_reject_invalid_combinations() -> None:
    with pytest.raises(ValidationError, match="refusal_reason"):
        WorkflowInput(
            run_id="run-1",
            workflow_kind=WorkflowKind.W1,
            query="Calculate refund.",
            policy_allowed=True,
            refusal_reason="Should not be set",
        )

    with pytest.raises(ValidationError):
        WorkflowInput(
            run_id="run-2",
            workflow_kind=WorkflowKind.W1,
            query="Calculate refund.",
            max_total_steps=True,  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError, match="illegal step transition"):
        StepAttemptRecord(
            attempt_number=1,
            state_history=(StepLifecycleState.PENDING, StepLifecycleState.SUCCEEDED),
            final_state=StepLifecycleState.SUCCEEDED,
            executor_kind="tool",
            duration_ns=10,
        )

    with pytest.raises(ValidationError, match="final_output"):
        StepExecutionRecord(
            step_id="retrieve_policy",
            step_kind=StepKind.RETRIEVAL,
            state=StepLifecycleState.SUCCEEDED,
            final_output=None,
        )


def test_workflow_execution_state_json_round_trip() -> None:
    w2 = build_w2_workflow()
    output = StepOutputPayload(
        step_id="retrieve_passages",
        step_kind=StepKind.RETRIEVAL,
        data={"passages": ["Section 4.1"]},
    )
    attempt = StepAttemptRecord(
        attempt_number=1,
        state_history=(
            StepLifecycleState.PENDING,
            StepLifecycleState.READY,
            StepLifecycleState.RUNNING,
            StepLifecycleState.VALIDATING,
            StepLifecycleState.SUCCEEDED,
        ),
        final_state=StepLifecycleState.SUCCEEDED,
        executor_kind="tool",
        output=output,
        validator_passed=True,
        validator_message="Grounded passages present.",
        duration_ns=1_000,
    )
    state = WorkflowExecutionState(
        run_id="run-roundtrip",
        workflow_kind=WorkflowKind.W2,
        plan_hash=w2.canonical_plan_hash(),
        lifecycle_state=WorkflowLifecycleState.COMPLETED,
        terminal_outcome=TaskTerminalOutcome.ANSWER,
        terminal_reason="Completed.",
        fixed_model_tier=ModelTier.SMALL,
        step_states={
            "retrieve_passages": StepExecutionRecord(
                step_id="retrieve_passages",
                step_kind=StepKind.RETRIEVAL,
                state=StepLifecycleState.SUCCEEDED,
                attempts=(attempt,),
                final_output=output,
            )
        },
        execution_order=("retrieve_passages",),
        total_steps_executed=1,
        total_wall_ns=5_000,
    )

    payload = state.model_dump_json()
    restored = WorkflowExecutionState.model_validate_json(payload)
    assert restored == state


def test_mandatory_steps_and_dependency_enforcement() -> None:
    # W1 missing CALCULATOR step must fail.
    with pytest.raises(ValidationError, match="missing mandatory step kinds"):
        WorkflowDefinition(
            workflow_kind=WorkflowKind.W1,
            steps=(
                WorkflowStepSpec(step_id="r", kind=StepKind.RETRIEVAL, description="Retrieve."),
                WorkflowStepSpec(
                    step_id="e",
                    kind=StepKind.LLM_EXTRACT,
                    description="Extract.",
                    depends_on=("r",),
                ),
                WorkflowStepSpec(
                    step_id="d",
                    kind=StepKind.LLM_DRAFT,
                    description="Draft.",
                    depends_on=("e",),
                ),
                WorkflowStepSpec(
                    step_id="v",
                    kind=StepKind.VALIDATE,
                    description="Validate.",
                    depends_on=("d",),
                ),
            ),
        )

    # W1 with all kinds present, but CALCULATOR bypassing LLM_EXTRACT dependency.
    with pytest.raises(ValidationError, match="missing required upstream dependencies"):
        WorkflowDefinition(
            workflow_kind=WorkflowKind.W1,
            steps=(
                WorkflowStepSpec(step_id="r", kind=StepKind.RETRIEVAL, description="Retrieve."),
                WorkflowStepSpec(
                    step_id="e",
                    kind=StepKind.LLM_EXTRACT,
                    description="Extract.",
                    depends_on=("r",),
                ),
                WorkflowStepSpec(
                    step_id="c",
                    kind=StepKind.CALCULATOR,
                    description="Calc directly from retrieval.",
                    depends_on=("r",),
                ),
                WorkflowStepSpec(
                    step_id="d",
                    kind=StepKind.LLM_DRAFT,
                    description="Draft.",
                    depends_on=("e", "c"),
                ),
                WorkflowStepSpec(
                    step_id="v",
                    kind=StepKind.VALIDATE,
                    description="Validate.",
                    depends_on=("d",),
                ),
            ),
        )

    # Retrieval step cannot declare upstream dependencies.
    with pytest.raises(ValidationError, match="cannot have dependencies"):
        WorkflowDefinition(
            workflow_kind=WorkflowKind.W2,
            steps=(
                WorkflowStepSpec(
                    step_id="r",
                    kind=StepKind.RETRIEVAL,
                    description="Retrieve.",
                    depends_on=("a",),
                ),
                WorkflowStepSpec(step_id="a", kind=StepKind.LLM_QA, description="QA."),
                WorkflowStepSpec(
                    step_id="s",
                    kind=StepKind.LLM_SUMMARY,
                    description="Summary.",
                    depends_on=("a",),
                ),
                WorkflowStepSpec(
                    step_id="v",
                    kind=StepKind.VALIDATE,
                    description="Validate.",
                    depends_on=("s",),
                ),
            ),
        )


def test_deserialized_state_and_terminal_outcome_invariants() -> None:
    w2 = build_w2_workflow()
    plan_hash = w2.canonical_plan_hash()
    output = StepOutputPayload(
        step_id="retrieve_passages",
        step_kind=StepKind.RETRIEVAL,
        data={"ok": True},
    )
    ok_attempt = StepAttemptRecord(
        attempt_number=1,
        state_history=(
            StepLifecycleState.PENDING,
            StepLifecycleState.READY,
            StepLifecycleState.RUNNING,
            StepLifecycleState.VALIDATING,
            StepLifecycleState.SUCCEEDED,
        ),
        final_state=StepLifecycleState.SUCCEEDED,
        executor_kind="tool",
        output=output,
        validator_passed=True,
        validator_message="Valid.",
        duration_ns=10,
    )
    ok_rec = StepExecutionRecord(
        step_id="retrieve_passages",
        step_kind=StepKind.RETRIEVAL,
        state=StepLifecycleState.SUCCEEDED,
        attempts=(ok_attempt,),
        final_output=output,
    )

    # ABSTAIN with 0 steps or with a SUCCEEDED terminating step is rejected.
    with pytest.raises(
        ValidationError, match="ABSTAIN outcome requires at least one executed step"
    ):
        WorkflowExecutionState(
            run_id="bad-abstain-empty",
            workflow_kind=WorkflowKind.W2,
            plan_hash=plan_hash,
            lifecycle_state=WorkflowLifecycleState.COMPLETED,
            terminal_outcome=TaskTerminalOutcome.ABSTAIN,
            terminal_reason="Missing evidence.",
            fixed_model_tier=ModelTier.SMALL,
            step_states={
                "retrieve_passages": StepExecutionRecord(
                    step_id="retrieve_passages",
                    step_kind=StepKind.RETRIEVAL,
                    state=StepLifecycleState.PENDING,
                )
            },
            execution_order=(),
            total_steps_executed=0,
            total_wall_ns=10,
        )

    with pytest.raises(ValidationError, match="terminating step to halt as FAILED"):
        WorkflowExecutionState(
            run_id="bad-abstain-succeeded",
            workflow_kind=WorkflowKind.W2,
            plan_hash=plan_hash,
            lifecycle_state=WorkflowLifecycleState.COMPLETED,
            terminal_outcome=TaskTerminalOutcome.ABSTAIN,
            terminal_reason="Missing evidence.",
            fixed_model_tier=ModelTier.SMALL,
            step_states={"retrieve_passages": ok_rec},
            execution_order=("retrieve_passages",),
            total_steps_executed=1,
            total_wall_ns=10,
        )

    # Mismatched total_steps_executed vs execution_order and step_states key mismatch rejected.
    with pytest.raises(ValidationError, match="total_steps_executed"):
        WorkflowExecutionState(
            run_id="bad-count",
            workflow_kind=WorkflowKind.W2,
            plan_hash=plan_hash,
            lifecycle_state=WorkflowLifecycleState.COMPLETED,
            terminal_outcome=TaskTerminalOutcome.ANSWER,
            terminal_reason="Done.",
            fixed_model_tier=ModelTier.SMALL,
            step_states={"retrieve_passages": ok_rec},
            execution_order=("retrieve_passages",),
            total_steps_executed=0,
            total_wall_ns=10,
        )

    with pytest.raises(ValidationError, match="does not match record step_id"):
        WorkflowExecutionState(
            run_id="bad-key",
            workflow_kind=WorkflowKind.W2,
            plan_hash=plan_hash,
            lifecycle_state=WorkflowLifecycleState.COMPLETED,
            terminal_outcome=TaskTerminalOutcome.ANSWER,
            terminal_reason="Done.",
            fixed_model_tier=ModelTier.SMALL,
            step_states={"wrong_key": ok_rec},
            execution_order=("wrong_key",),
            total_steps_executed=1,
            total_wall_ns=10,
        )

    # Tool attempt cannot specify model_tag; FAILED step cannot keep final_output.
    with pytest.raises(ValidationError, match="tool step attempt cannot record model_tag"):
        StepAttemptRecord(
            attempt_number=1,
            state_history=(StepLifecycleState.PENDING, StepLifecycleState.READY),
            final_state=StepLifecycleState.READY,
            executor_kind="tool",
            model_tag="qwen2.5:1.5b-instruct-q4_K_M",
            duration_ns=5,
        )

    with pytest.raises(ValidationError, match="FAILED step cannot record final_output"):
        StepExecutionRecord(
            step_id="retrieve_passages",
            step_kind=StepKind.RETRIEVAL,
            state=StepLifecycleState.FAILED,
            attempts=(
                StepAttemptRecord(
                    attempt_number=1,
                    state_history=(StepLifecycleState.PENDING, StepLifecycleState.FAILED),
                    final_state=StepLifecycleState.FAILED,
                    executor_kind="tool",
                    duration_ns=5,
                ),
            ),
            final_output=output,
        )
