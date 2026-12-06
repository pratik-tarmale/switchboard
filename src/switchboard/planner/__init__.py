"""Typed workflow contracts and predefined W1/W2 templates."""

from switchboard.planner.contracts import (
    LEGAL_STEP_TRANSITIONS,
    MAX_WORKFLOW_STEPS,
    RoutingDecision,
    StepAttemptRecord,
    StepExecutionRecord,
    StepInputPayload,
    StepKind,
    StepLifecycleState,
    StepOutputPayload,
    WorkflowDefinition,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowKind,
    WorkflowLifecycleState,
    WorkflowStepSpec,
    is_llm_step_kind,
    validate_step_transition,
)
from switchboard.planner.templates import (
    build_w1_workflow,
    build_w2_workflow,
    get_workflow_template,
)

__all__ = [
    "LEGAL_STEP_TRANSITIONS",
    "MAX_WORKFLOW_STEPS",
    "RoutingDecision",
    "StepAttemptRecord",
    "StepExecutionRecord",
    "StepInputPayload",
    "StepKind",
    "StepLifecycleState",
    "StepOutputPayload",
    "WorkflowDefinition",
    "WorkflowExecutionState",
    "WorkflowInput",
    "WorkflowKind",
    "WorkflowLifecycleState",
    "WorkflowStepSpec",
    "build_w1_workflow",
    "build_w2_workflow",
    "get_workflow_template",
    "is_llm_step_kind",
    "validate_step_transition",
]
