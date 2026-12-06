# ADR-0009: Bounded Workflow Contracts and Deterministic Sequential Runtime

**Status:** Proposed (Stage 2A)  
**Date:** 2026-12-06

## Context
Stage 2 introduces multi-step W1 and W2 workflows built atop Stage 1's inference executor abstraction (`InferenceExecutor`), pinned configuration (`SwitchboardConfig`), and strict contracts (`StrictContractModel`). Before adding retrieval, live LLM steps, retries, escalation, or SQLite persistence, Switchboard needs strict typed workflow DAG definitions, explicit legal step-state transitions, and a deterministic sequential state machine that isolates infrastructure execution outcomes from task-level semantic outcomes.

## Decision
1. **Bounded Predefined DAG Templates (`switchboard.planner`):**
   - `WorkflowDefinition` enforces `1 <= len(steps) <= 6` (`MAX_WORKFLOW_STEPS`), unique lowercase `step_id`s, unique declared dependencies, template-allowed `StepKind` subsets (`W1` vs `W2`), and DAG acyclicity via Kahn's topological sort.
   - `canonical_plan_hash()` hashes the normalized serialized workflow plan (`SHA-256`) so runs can verify plan identity cleanly.
   - Predefined templates live in `src/switchboard/planner/templates.py`: W1 (`5` steps: `retrieve_policy -> extract_thresholds -> calculate_amount -> draft_letter -> validate_letter`) and W2 (`4` steps: `retrieve_passages -> answer_with_citations -> structured_summary -> validate_summary`).
2. **Explicit Step Lifecycle State Machine:**
   - `StepLifecycleState` defines `PENDING`, `READY`, `RUNNING`, `VALIDATING`, `SUCCEEDED`, `RETRYABLE`, `ESCALATION_PENDING`, and `FAILED` with an explicit `LEGAL_STEP_TRANSITIONS` table enforced by `validate_step_transition()` and `StepAttemptRecord`.
   - Stage 2A prohibits implicit retries or model escalation: `SequentialWorkflowRuntime` executes at most `attempt_number = 1` per step on a fixed `ModelTier` (`SMALL` or `LARGE`) resolved from `SwitchboardConfig`. Attempting to escalate inside a custom `PromptBuilder` fails safely before executor invocation.
3. **Separated Task Outcomes vs. Infrastructure Failures (`switchboard.runtime`):**
   - `SequentialWorkflowRuntime` injects `InferenceExecutor` (for LLM steps), `ToolStepRunner` (for `RETRIEVAL`, `CALCULATOR`, `VALIDATE`), and `StepValidator`.
   - Policy denials (pre-run gateway or mid-run step/validator flags) terminate with `TaskTerminalOutcome.REFUSE`; missing evidence terminates with `TaskTerminalOutcome.ABSTAIN`; executor errors, invalid/mismatched outputs, crashes, and budget overruns terminate with `TaskTerminalOutcome.FAILED`; full validated execution ends in `TaskTerminalOutcome.ANSWER`.
   - Complete `WorkflowExecutionState` records (`step_states`, `execution_order`, `InferenceResult` telemetry, `plan_hash`, timings) round-trip through Pydantic JSON serialization to prepare for future checkpoint/resume.

## Consequences
- All workflow graph invariants, state transitions, fixed-model execution, and outcome classifications are verified offline with `MockExecutor` and injected test doubles with zero network or SQLite dependencies.
- Retrieval, live LLM step prompts/validators, bounded retry/escalation policies, adaptive routing, and SQLite checkpointing remain cleanly deferred to subsequent Stage 2 tasks.
