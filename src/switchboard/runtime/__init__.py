"""Sequential workflow state machine and unified Stage 2 pipeline runners."""

from switchboard.runtime.fault_injection import (
    FaultInjectingExecutor,
    FaultKind,
    FaultSpec,
    build_checkpoint_fault_hook,
)
from switchboard.runtime.pipeline import (
    WORKFLOW_PROFILES,
    SwitchboardWorkflowRunner,
    W1WorkflowRunner,
    W2WorkflowRunner,
    WorkflowProfile,
    build_w1_prompt_builder,
    build_w2_prompt_builder,
    build_workflow_prompt_builder,
    execute_workflow,
    summarize_w1_run,
    summarize_w2_run,
    summarize_workflow_run,
)
from switchboard.runtime.state_machine import (
    PromptBuilder,
    SequentialWorkflowRuntime,
    StepValidationResult,
    StepValidator,
    ToolStepRunner,
    default_prompt_builder,
)
from switchboard.runtime.w1_workflow import (
    W1_ATTENDANCE_RULE_ID,
    W1_TUITION_REFUND_RULE_ID,
    W1ToolRunner,
    derive_trusted_w1_calculation,
)
from switchboard.runtime.w2_workflow import W2ToolRunner

__all__ = [
    "FaultInjectingExecutor",
    "FaultKind",
    "FaultSpec",
    "PromptBuilder",
    "SequentialWorkflowRuntime",
    "StepValidationResult",
    "StepValidator",
    "SwitchboardWorkflowRunner",
    "ToolStepRunner",
    "W1ToolRunner",
    "W1WorkflowRunner",
    "W1_ATTENDANCE_RULE_ID",
    "W1_TUITION_REFUND_RULE_ID",
    "W2ToolRunner",
    "W2WorkflowRunner",
    "WORKFLOW_PROFILES",
    "WorkflowProfile",
    "build_checkpoint_fault_hook",
    "build_w1_prompt_builder",
    "build_w2_prompt_builder",
    "build_workflow_prompt_builder",
    "default_prompt_builder",
    "derive_trusted_w1_calculation",
    "execute_workflow",
    "summarize_w1_run",
    "summarize_w2_run",
    "summarize_workflow_run",
]
