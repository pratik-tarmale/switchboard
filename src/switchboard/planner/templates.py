"""Predefined bounded DAG templates for Switchboard v3 workflows W1 and W2."""

from __future__ import annotations

from switchboard.planner.contracts import (
    StepKind,
    WorkflowDefinition,
    WorkflowKind,
    WorkflowStepSpec,
)


def build_w1_workflow() -> WorkflowDefinition:
    """Build W1: Policy calculation + letter (5 steps, <= 6 steps)."""
    return WorkflowDefinition(
        workflow_kind=WorkflowKind.W1,
        template_version="v1",
        steps=(
            WorkflowStepSpec(
                step_id="retrieve_policy",
                kind=StepKind.RETRIEVAL,
                description="Retrieve relevant policy clauses from the frozen corpus",
                depends_on=(),
                max_attempts=1,
            ),
            WorkflowStepSpec(
                step_id="extract_thresholds",
                kind=StepKind.LLM_EXTRACT,
                description="Extract numeric thresholds and conditions as structured JSON",
                depends_on=("retrieve_policy",),
                max_attempts=1,
            ),
            WorkflowStepSpec(
                step_id="calculate_amount",
                kind=StepKind.CALCULATOR,
                description="Run deterministic monetary/attendance policy calculation",
                depends_on=("extract_thresholds",),
                max_attempts=1,
            ),
            WorkflowStepSpec(
                step_id="draft_letter",
                kind=StepKind.LLM_DRAFT,
                description="Draft policy determination letter grounded in clauses and calculation",
                depends_on=("retrieve_policy", "extract_thresholds", "calculate_amount"),
                max_attempts=1,
            ),
            WorkflowStepSpec(
                step_id="validate_letter",
                kind=StepKind.VALIDATE,
                description="Validate letter schema, citations, and calculated numbers",
                depends_on=("extract_thresholds", "calculate_amount", "draft_letter"),
                max_attempts=1,
            ),
        ),
    )


def build_w2_workflow() -> WorkflowDefinition:
    """Build W2: Document Q&A + structured summary (4 steps, <= 6 steps)."""
    return WorkflowDefinition(
        workflow_kind=WorkflowKind.W2,
        template_version="v1",
        steps=(
            WorkflowStepSpec(
                step_id="retrieve_passages",
                kind=StepKind.RETRIEVAL,
                description="Retrieve relevant document passages from the frozen corpus",
                depends_on=(),
                max_attempts=1,
            ),
            WorkflowStepSpec(
                step_id="answer_with_citations",
                kind=StepKind.LLM_QA,
                description="Answer the query directly with explicit passage citations",
                depends_on=("retrieve_passages",),
                max_attempts=1,
            ),
            WorkflowStepSpec(
                step_id="structured_summary",
                kind=StepKind.LLM_SUMMARY,
                description="Synthesize cited findings into a structured summary schema",
                depends_on=("retrieve_passages", "answer_with_citations"),
                max_attempts=1,
            ),
            WorkflowStepSpec(
                step_id="validate_summary",
                kind=StepKind.VALIDATE,
                description="Validate citations, summary schema, and grounding checks",
                depends_on=("answer_with_citations", "structured_summary"),
                max_attempts=1,
            ),
        ),
    )


def get_workflow_template(kind: WorkflowKind) -> WorkflowDefinition:
    """Return the predefined bounded workflow DAG for ``kind``."""
    if kind == WorkflowKind.W1:
        return build_w1_workflow()
    return build_w2_workflow()
