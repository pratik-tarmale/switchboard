"""Deterministic sequential workflow state machine for Stage 2A."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import nullcontext
from time import perf_counter_ns
from typing import Any, Literal, Protocol

from pydantic import Field, StrictBool

from switchboard.config import HARDWARE_VALIDATED_MAX_CTX, SwitchboardConfig
from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ModelTier,
    RoutingStrategyId,
    StrictContractModel,
    TaskTerminalOutcome,
)
from switchboard.executors.base import InferenceExecutor
from switchboard.planner.contracts import (
    MAX_TOTAL_WORKFLOW_ATTEMPTS,
    MAX_WORKFLOW_STEPS,
    RoutingDecision,
    StepAttemptRecord,
    StepExecutionRecord,
    StepInputPayload,
    StepLifecycleState,
    StepOutputPayload,
    WorkflowDefinition,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowLifecycleState,
    WorkflowStepSpec,
    is_llm_step_kind,
    validate_step_transition,
)
from switchboard.router.contracts import (
    ESCALATION_ELIGIBLE_CATEGORIES,
    RoutingBudget,
    RoutingContext,
    StepRouter,
)
from switchboard.router.features import schema_field_count_for_step
from switchboard.router.strategies import (
    AdaptiveRequestRouter,
    AdaptiveStepRouter,
    build_router,
    observe_approved_residency,
)
from switchboard.runtime._tokens import estimate_tokens
from switchboard.storage.sqlite import (
    CheckpointMismatchError,
    SQLiteCheckpointStore,
    WorkflowCheckpoint,
)


class StepValidationResult(StrictContractModel):
    """Typed result returned by an injected step validator."""

    valid: StrictBool
    reason: str = Field(min_length=1, max_length=512)
    failure_category: str | None = Field(default=None, min_length=1, max_length=64)
    evidence_missing: StrictBool = False
    policy_denied: StrictBool = False
    normalized_data: dict[str, Any] | None = None


class ToolStepRunner(Protocol):
    """Protocol for deterministic non-LLM workflow steps (retrieval, calculator, validate)."""

    def run_step(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
    ) -> StepOutputPayload:
        """Execute a deterministic non-LLM step."""


class StepValidator(Protocol):
    """Protocol for validating step outputs before advancing the workflow."""

    def validate(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> StepValidationResult:
        """Validate the output produced by a workflow step."""


PromptBuilder = Callable[[WorkflowStepSpec, StepInputPayload, ModelIdentity], InferenceRequest]


def default_prompt_builder(
    step: WorkflowStepSpec,
    step_input: StepInputPayload,
    model: ModelIdentity,
) -> InferenceRequest:
    """Construct a bounded deterministic InferenceRequest for an LLM workflow step."""
    upstream_json = json.dumps(step_input.upstream_outputs, sort_keys=True, separators=(",", ":"))
    prompt = (
        f"Workflow={step_input.workflow_kind} Step={step.step_id} ({step.kind})\n"
        f"Goal={step.description}\n"
        f"Query={step_input.query}\n"
        f"Upstream={upstream_json}"
    )
    return InferenceRequest(
        request_id=f"{step_input.run_id}:{step.step_id}:attempt{step_input.attempt_number}",
        step_id=step.step_id,
        model=model,
        prompt=prompt,
        config=InferenceConfig(
            num_ctx=2048,
            num_predict=160,
            temperature=0.0,
            seed=42,
            keep_alive="5m",
        ),
    )


def _count_upstream_hits(upstream_outputs: dict[str, Any]) -> int:
    for payload in upstream_outputs.values():
        if isinstance(payload, dict) and payload.get("step_kind") == "retrieval":
            data = payload.get("data")
            if isinstance(data, dict) and isinstance(data.get("hits"), list):
                return min(32, len(data["hits"]))
    return 0


def _resolve_failure_category(validation: StepValidationResult | None) -> str | None:
    if validation is None:
        return None
    if validation.failure_category is not None:
        return validation.failure_category
    reason = validation.reason
    if reason.startswith("[") and "]" in reason:
        tag = reason[1 : reason.index("]")].strip()
        if tag:
            return tag
    return None


def _advance_history(
    history: list[StepLifecycleState],
    target: StepLifecycleState,
) -> StepLifecycleState:
    current = history[-1]
    validate_step_transition(current, target)
    history.append(target)
    return target


def _classify_non_success_outcome(
    step: WorkflowStepSpec,
    output: StepOutputPayload | None,
    validation: StepValidationResult | None,
    error: ExecutionError | None,
    runtime_failure_message: str | None = None,
) -> tuple[TaskTerminalOutcome, str]:
    if error is not None:
        return TaskTerminalOutcome.FAILED, f"Step '{step.step_id}' failed: {error.message}"
    if runtime_failure_message is not None:
        return TaskTerminalOutcome.FAILED, runtime_failure_message
    if validation is not None and validation.policy_denied:
        return TaskTerminalOutcome.REFUSE, validation.reason
    if output is not None and output.policy_denied:
        reason = output.terminal_reason or (
            validation.reason if validation is not None and not validation.valid else None
        )
        return TaskTerminalOutcome.REFUSE, reason or f"Policy denied during step '{step.step_id}'."
    if validation is not None and validation.evidence_missing:
        return TaskTerminalOutcome.ABSTAIN, validation.reason
    if output is not None and output.evidence_missing:
        reason = output.terminal_reason or (
            validation.reason if validation is not None and not validation.valid else None
        )
        return (
            TaskTerminalOutcome.ABSTAIN,
            reason or f"Insufficient evidence to complete step '{step.step_id}'.",
        )
    if validation is not None and not validation.valid:
        return (
            TaskTerminalOutcome.FAILED,
            f"Validation failed for step '{step.step_id}': {validation.reason}",
        )
    return TaskTerminalOutcome.FAILED, f"Step '{step.step_id}' did not succeed."


class SequentialWorkflowRuntime:
    """Deterministic sequential workflow state machine for Stage 2A.

    Executes predefined bounded workflow DAGs in topological order using injected
    ``InferenceExecutor``, ``ToolStepRunner``, and ``StepValidator`` collaborators.
    Model selection is fixed per run (no escalation, no implicit retries).
    """

    def __init__(
        self,
        *,
        config: SwitchboardConfig,
        llm_executor: InferenceExecutor,
        tool_runner: ToolStepRunner,
        validator: StepValidator,
        prompt_builder: PromptBuilder | None = None,
        router: StepRouter | None = None,
    ) -> None:
        self._config = config
        self._llm_executor = llm_executor
        self._tool_runner = tool_runner
        self._validator = validator
        self._prompt_builder = prompt_builder or default_prompt_builder
        self._router = router

    def _extract_preview_metadata(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
    ) -> tuple[int | None, int | None, int]:
        """Extract clamped prompt tokens, output cap, and packed evidence count."""
        preview_prompt_tokens: int | None = None
        preview_output_cap: int | None = None
        evidence_count = _count_upstream_hits(step_input.upstream_outputs)
        try:
            preview_req = self._prompt_builder(step, step_input, self._config.small_model)
        except Exception:
            preview_req = None
        if preview_req is not None:
            preview_output_cap = min(256, preview_req.config.num_predict)
            max_prompt_budget = max(1, HARDWARE_VALIDATED_MAX_CTX - preview_output_cap - 64)
            preview_prompt_tokens = min(
                max_prompt_budget,
                preview_req.config.num_ctx,
                estimate_tokens(preview_req.prompt),
            )
            packed_count = preview_req.prompt.count("[UNTRUSTED_EVIDENCE ")
            if packed_count > 0:
                evidence_count = min(32, packed_count)
        return preview_prompt_tokens, preview_output_cap, evidence_count

    def _extract_future_preview_metadata(
        self,
        future_step: WorkflowStepSpec,
        *,
        workflow_input: WorkflowInput,
        completed_upstream_outputs: dict[str, dict[str, Any]],
        prior_llm_steps: int,
    ) -> tuple[int | None, int | None, int]:
        """Causal future-step approximation; future JSON/tokenizer sizes remain unknown."""
        causal_upstream = {
            dep_id: completed_upstream_outputs[dep_id]
            for dep_id in future_step.depends_on
            if dep_id in completed_upstream_outputs
        }
        causal_input = StepInputPayload(
            run_id=workflow_input.run_id,
            workflow_kind=workflow_input.workflow_kind,
            step_id=future_step.step_id,
            step_kind=future_step.kind,
            attempt_number=1,
            query=workflow_input.query,
            upstream_outputs=causal_upstream,
        )
        base_prompt, fut_out_cap, fut_evidence_count = self._extract_preview_metadata(
            future_step, causal_input
        )
        if base_prompt is None:
            return None, fut_out_cap, fut_evidence_count
        out_cap = fut_out_cap or 192
        max_ctx_prompt = max(1, HARDWARE_VALIDATED_MAX_CTX - out_cap - 64)
        # Output-cap approximation, clipped to the execution envelope, not a proven
        # upper bound on future prompt tokens. Actual prompts are packed/guarded later.
        future_prompt_est = min(max_ctx_prompt, base_prompt + prior_llm_steps * out_cap)
        return future_prompt_est, fut_out_cap, fut_evidence_count

    def _build_completed_state(
        self,
        *,
        workflow: WorkflowDefinition,
        workflow_input: WorkflowInput,
        plan_hash: str,
        outcome: TaskTerminalOutcome,
        reason: str,
        step_records: dict[str, StepExecutionRecord],
        execution_order: list[str],
        run_start_ns: int,
        routing_strategy: RoutingStrategyId | None,
        effective_fixed_tier: ModelTier | None,
        total_routing_wall_ns: int,
        total_escalations: int = 0,
        prior_elapsed_ns: int = 0,
    ) -> WorkflowExecutionState:
        return WorkflowExecutionState(
            run_id=workflow_input.run_id,
            workflow_kind=workflow.workflow_kind,
            plan_hash=plan_hash,
            lifecycle_state=WorkflowLifecycleState.COMPLETED,
            terminal_outcome=outcome,
            terminal_reason=reason,
            routing_strategy=routing_strategy,
            fixed_model_tier=effective_fixed_tier,
            step_states=step_records,
            execution_order=tuple(execution_order),
            total_steps_executed=len(execution_order),
            total_wall_ns=prior_elapsed_ns + max(1, perf_counter_ns() - run_start_ns),
            total_routing_wall_ns=total_routing_wall_ns,
            total_escalations=total_escalations,
        )

    def _persist_checkpoint(
        self,
        *,
        checkpoint_store: SQLiteCheckpointStore | None,
        workflow_input: WorkflowInput,
        state: WorkflowExecutionState,
        corpus_hash: str | None,
        cached_request_tier: ModelTier | None,
        pending_escalation_category: str | None,
        prior_elapsed_ns: int,
        run_start_ns: int,
        step_budget: int,
        attempt_budget: int,
        escalation_budget: int,
        on_checkpoint_saved: Callable[[WorkflowCheckpoint], None] | None,
    ) -> None:
        if checkpoint_store is None:
            return
        total_attempts = sum(len(rec.attempts) for rec in state.step_states.values())
        elapsed_total_ns = (
            state.total_wall_ns
            if state.lifecycle_state == WorkflowLifecycleState.COMPLETED
            else (prior_elapsed_ns + max(1, perf_counter_ns() - run_start_ns))
        )
        ckpt = WorkflowCheckpoint(
            workflow_input=workflow_input,
            state=state,
            corpus_hash=corpus_hash,
            small_model_digest=self._config.small_model.digest,
            large_model_digest=self._config.large_model.digest,
            residency_regime=self._config.residency_regime,
            cached_request_tier=cached_request_tier,
            pending_escalation_category=pending_escalation_category,
            prior_elapsed_ns=elapsed_total_ns,
            total_attempts_used=total_attempts,
            step_budget=step_budget,
            attempt_budget=attempt_budget,
            escalation_budget=escalation_budget,
        )
        checkpoint_store.save_checkpoint(ckpt)
        if on_checkpoint_saved is not None:
            on_checkpoint_saved(ckpt)

    def _resolve_active_router(
        self,
        workflow_input: WorkflowInput,
    ) -> tuple[StepRouter | None, RoutingStrategyId | None, ModelTier | None]:
        active_router: StepRouter | None = self._router
        if active_router is not None:
            if (
                workflow_input.routing_strategy is not None
                and active_router.strategy_id != workflow_input.routing_strategy
            ):
                raise ValueError(
                    f"Injected router strategy '{active_router.strategy_id.value}' conflicts with "
                    f"workflow_input.routing_strategy '{workflow_input.routing_strategy.value}'."
                )
        elif workflow_input.routing_strategy is not None:
            if workflow_input.routing_strategy in (RoutingStrategyId.D, RoutingStrategyId.E):
                active_router = build_router(
                    workflow_input.routing_strategy,
                    max_escalations=workflow_input.max_escalations,
                )
            else:
                active_router = build_router(workflow_input.routing_strategy)

        if active_router is None:
            return None, None, workflow_input.fixed_model_tier

        strategy_id = active_router.strategy_id
        if strategy_id == RoutingStrategyId.A:
            return active_router, strategy_id, ModelTier.SMALL
        if strategy_id == RoutingStrategyId.B:
            return active_router, strategy_id, ModelTier.LARGE
        return active_router, strategy_id, None

    def run(
        self,
        workflow: WorkflowDefinition,
        workflow_input: WorkflowInput,
        *,
        checkpoint_store: SQLiteCheckpointStore | None = None,
        resume: bool = False,
        corpus_hash: str | None = None,
        on_checkpoint_saved: Callable[[WorkflowCheckpoint], None] | None = None,
    ) -> WorkflowExecutionState:
        """Execute a workflow sequentially with optional durable SQLite checkpointing/resume."""
        if workflow.workflow_kind != workflow_input.workflow_kind:
            msg = (
                f"Workflow kind mismatch: definition is {workflow.workflow_kind}, "
                f"input is {workflow_input.workflow_kind}."
            )
            raise ValueError(msg)
        if resume and checkpoint_store is None:
            raise ValueError("resume=True requires a checkpoint_store")

        claim_cm = (
            checkpoint_store.claim_run(workflow_input.run_id)
            if checkpoint_store is not None
            else nullcontext()
        )
        with claim_cm:
            return self._run_claimed(
                workflow=workflow,
                workflow_input=workflow_input,
                checkpoint_store=checkpoint_store,
                resume=resume,
                corpus_hash=corpus_hash,
                on_checkpoint_saved=on_checkpoint_saved,
            )

    def _run_claimed(
        self,
        *,
        workflow: WorkflowDefinition,
        workflow_input: WorkflowInput,
        checkpoint_store: SQLiteCheckpointStore | None,
        resume: bool,
        corpus_hash: str | None,
        on_checkpoint_saved: Callable[[WorkflowCheckpoint], None] | None,
    ) -> WorkflowExecutionState:

        run_start_ns = perf_counter_ns()
        plan_hash = workflow.canonical_plan_hash()
        topo_order = workflow.topological_order()
        active_router, routing_strategy, effective_fixed_tier = self._resolve_active_router(
            workflow_input
        )
        step_budget = min(workflow_input.max_total_steps, MAX_WORKFLOW_STEPS)
        attempt_budget = min(workflow_input.max_total_attempts, MAX_TOTAL_WORKFLOW_ATTEMPTS)
        router_max_esc = getattr(active_router, "max_escalations", MAX_WORKFLOW_STEPS)
        escalation_budget = min(workflow_input.max_escalations, router_max_esc)

        prior_elapsed_ns = 0
        total_routing_wall_ns = 0
        total_attempts_used = 0
        total_escalations = 0
        cached_request_tier: ModelTier | None = None
        pending_escalation_category: str | None = None
        execution_order: list[str] = []
        upstream_outputs: dict[str, dict[str, Any]] = {}
        succeeded_steps: set[str] = set()

        step_records: dict[str, StepExecutionRecord] = {
            step_id: StepExecutionRecord(
                step_id=step_id,
                step_kind=workflow.step_by_id(step_id).kind,
                state=StepLifecycleState.PENDING,
            )
            for step_id in topo_order
        }

        if checkpoint_store is not None and resume:
            ckpt = checkpoint_store.load_checkpoint(
                workflow_input.run_id,
                expected_workflow=workflow,
                expected_input=workflow_input,
                expected_config=self._config,
                expected_corpus_hash=corpus_hash,
                expected_strategy=routing_strategy,
                expected_fixed_tier=effective_fixed_tier,
            )
            if ckpt.state.lifecycle_state == WorkflowLifecycleState.COMPLETED:
                return ckpt.state
            step_records = dict(ckpt.state.step_states)
            execution_order = list(ckpt.state.execution_order)
            succeeded_steps = {
                sid
                for sid, rec in step_records.items()
                if rec.state == StepLifecycleState.SUCCEEDED
            }
            upstream_outputs = {
                sid: {
                    "step_kind": str(rec.step_kind),
                    "data": dict(rec.final_output.data),
                    "raw_text": rec.final_output.raw_text,
                }
                for sid, rec in step_records.items()
                if rec.state == StepLifecycleState.SUCCEEDED and rec.final_output is not None
            }
            total_attempts_used = ckpt.total_attempts_used
            total_escalations = ckpt.state.total_escalations
            total_routing_wall_ns = ckpt.state.total_routing_wall_ns
            cached_request_tier = ckpt.cached_request_tier
            pending_escalation_category = ckpt.pending_escalation_category
            prior_elapsed_ns = ckpt.prior_elapsed_ns
            step_budget = ckpt.step_budget
            attempt_budget = ckpt.attempt_budget
            escalation_budget = ckpt.escalation_budget
            # Never assume stale pre-crash residency: re-observe current live residency on resume.
            observe_approved_residency(self._llm_executor, self._config)
        elif checkpoint_store is not None and checkpoint_store.has_checkpoint(
            workflow_input.run_id
        ):
            raise CheckpointMismatchError(
                f"Checkpoint already exists for run_id={workflow_input.run_id!r}; "
                "pass resume=True to recover."
            )

        if not workflow_input.policy_allowed:
            reason = workflow_input.refusal_reason or "Request refused by workflow policy gate."
            final_state = self._build_completed_state(
                workflow=workflow,
                workflow_input=workflow_input,
                plan_hash=plan_hash,
                outcome=TaskTerminalOutcome.REFUSE,
                reason=reason,
                step_records=step_records,
                execution_order=[],
                run_start_ns=run_start_ns,
                routing_strategy=routing_strategy,
                effective_fixed_tier=effective_fixed_tier,
                total_routing_wall_ns=total_routing_wall_ns,
                prior_elapsed_ns=prior_elapsed_ns,
            )
            self._persist_checkpoint(
                checkpoint_store=checkpoint_store,
                workflow_input=workflow_input,
                state=final_state,
                corpus_hash=corpus_hash,
                cached_request_tier=cached_request_tier,
                pending_escalation_category=None,
                prior_elapsed_ns=prior_elapsed_ns,
                run_start_ns=run_start_ns,
                step_budget=step_budget,
                attempt_budget=attempt_budget,
                escalation_budget=escalation_budget,
                on_checkpoint_saved=on_checkpoint_saved,
            )
            return final_state

        if len(topo_order) > step_budget:
            final_state = self._build_completed_state(
                workflow=workflow,
                workflow_input=workflow_input,
                plan_hash=plan_hash,
                outcome=TaskTerminalOutcome.FAILED,
                reason=(
                    f"Workflow requires {len(topo_order)} steps, exceeding "
                    f"max_total_steps={step_budget}."
                ),
                step_records=step_records,
                execution_order=[],
                run_start_ns=run_start_ns,
                routing_strategy=routing_strategy,
                effective_fixed_tier=effective_fixed_tier,
                total_routing_wall_ns=total_routing_wall_ns,
                prior_elapsed_ns=prior_elapsed_ns,
            )
            self._persist_checkpoint(
                checkpoint_store=checkpoint_store,
                workflow_input=workflow_input,
                state=final_state,
                corpus_hash=corpus_hash,
                cached_request_tier=cached_request_tier,
                pending_escalation_category=None,
                prior_elapsed_ns=prior_elapsed_ns,
                run_start_ns=run_start_ns,
                step_budget=step_budget,
                attempt_budget=attempt_budget,
                escalation_budget=escalation_budget,
                on_checkpoint_saved=on_checkpoint_saved,
            )
            return final_state
        if len(topo_order) > attempt_budget:
            final_state = self._build_completed_state(
                workflow=workflow,
                workflow_input=workflow_input,
                plan_hash=plan_hash,
                outcome=TaskTerminalOutcome.FAILED,
                reason=(
                    f"Workflow requires {len(topo_order)} attempts, exceeding "
                    f"max_total_attempts={attempt_budget}."
                ),
                step_records=step_records,
                execution_order=[],
                run_start_ns=run_start_ns,
                routing_strategy=routing_strategy,
                effective_fixed_tier=effective_fixed_tier,
                total_routing_wall_ns=total_routing_wall_ns,
                prior_elapsed_ns=prior_elapsed_ns,
            )
            self._persist_checkpoint(
                checkpoint_store=checkpoint_store,
                workflow_input=workflow_input,
                state=final_state,
                corpus_hash=corpus_hash,
                cached_request_tier=cached_request_tier,
                pending_escalation_category=None,
                prior_elapsed_ns=prior_elapsed_ns,
                run_start_ns=run_start_ns,
                step_budget=step_budget,
                attempt_budget=attempt_budget,
                escalation_budget=escalation_budget,
                on_checkpoint_saved=on_checkpoint_saved,
            )
            return final_state

        if checkpoint_store is not None and not resume:
            init_state = WorkflowExecutionState(
                run_id=workflow_input.run_id,
                workflow_kind=workflow.workflow_kind,
                plan_hash=plan_hash,
                lifecycle_state=WorkflowLifecycleState.RUNNING,
                terminal_outcome=None,
                terminal_reason=None,
                routing_strategy=routing_strategy,
                fixed_model_tier=effective_fixed_tier,
                step_states=step_records,
                execution_order=(),
                total_steps_executed=0,
                total_wall_ns=1,
                total_routing_wall_ns=0,
                total_escalations=0,
            )
            self._persist_checkpoint(
                checkpoint_store=checkpoint_store,
                workflow_input=workflow_input,
                state=init_state,
                corpus_hash=corpus_hash,
                cached_request_tier=None,
                pending_escalation_category=None,
                prior_elapsed_ns=0,
                run_start_ns=run_start_ns,
                step_budget=step_budget,
                attempt_budget=attempt_budget,
                escalation_budget=escalation_budget,
                on_checkpoint_saved=on_checkpoint_saved,
            )

        for step_idx, step_id in enumerate(topo_order):
            existing_rec = step_records[step_id]
            if existing_rec.state == StepLifecycleState.SUCCEEDED:
                continue
            step = workflow.step_by_id(step_id)
            unmet = [dep for dep in step.depends_on if dep not in succeeded_steps]
            if unmet:
                final_state = self._build_completed_state(
                    workflow=workflow,
                    workflow_input=workflow_input,
                    plan_hash=plan_hash,
                    outcome=TaskTerminalOutcome.FAILED,
                    reason=f"Step '{step_id}' unmet dependencies: {unmet}.",
                    step_records=step_records,
                    execution_order=execution_order,
                    run_start_ns=run_start_ns,
                    routing_strategy=routing_strategy,
                    effective_fixed_tier=effective_fixed_tier,
                    total_routing_wall_ns=total_routing_wall_ns,
                    total_escalations=total_escalations,
                    prior_elapsed_ns=prior_elapsed_ns,
                )
                self._persist_checkpoint(
                    checkpoint_store=checkpoint_store,
                    workflow_input=workflow_input,
                    state=final_state,
                    corpus_hash=corpus_hash,
                    cached_request_tier=cached_request_tier,
                    pending_escalation_category=None,
                    prior_elapsed_ns=prior_elapsed_ns,
                    run_start_ns=run_start_ns,
                    step_budget=step_budget,
                    attempt_budget=attempt_budget,
                    escalation_budget=escalation_budget,
                    on_checkpoint_saved=on_checkpoint_saved,
                )
                return final_state
            if len(execution_order) >= step_budget or total_attempts_used >= attempt_budget:
                final_state = self._build_completed_state(
                    workflow=workflow,
                    workflow_input=workflow_input,
                    plan_hash=plan_hash,
                    outcome=TaskTerminalOutcome.FAILED,
                    reason=(
                        f"Cumulative workflow budget exhausted "
                        f"(steps={len(execution_order)}/{step_budget}, "
                        f"attempts={total_attempts_used}/{attempt_budget})."
                    ),
                    step_records=step_records,
                    execution_order=execution_order,
                    run_start_ns=run_start_ns,
                    routing_strategy=routing_strategy,
                    effective_fixed_tier=effective_fixed_tier,
                    total_routing_wall_ns=total_routing_wall_ns,
                    total_escalations=total_escalations,
                    prior_elapsed_ns=prior_elapsed_ns,
                )
                self._persist_checkpoint(
                    checkpoint_store=checkpoint_store,
                    workflow_input=workflow_input,
                    state=final_state,
                    corpus_hash=corpus_hash,
                    cached_request_tier=cached_request_tier,
                    pending_escalation_category=None,
                    prior_elapsed_ns=prior_elapsed_ns,
                    run_start_ns=run_start_ns,
                    step_budget=step_budget,
                    attempt_budget=attempt_budget,
                    escalation_budget=escalation_budget,
                    on_checkpoint_saved=on_checkpoint_saved,
                )
                return final_state

            if existing_rec.state == StepLifecycleState.ESCALATION_PENDING:
                step_attempts = list(existing_rec.attempts)
                attempt_number = len(step_attempts) + 1
                escalated_from_tier: ModelTier | None = ModelTier.SMALL
                prev_failure_category: str | None = pending_escalation_category
                pending_escalation_category = None
            else:
                step_attempts = []
                attempt_number = 1
                escalated_from_tier = None
                prev_failure_category = None
            remaining_steps_after = len(topo_order) - step_idx - 1

            while True:
                step_start_ns = perf_counter_ns()
                history: list[StepLifecycleState] = (
                    [StepLifecycleState.PENDING]
                    if attempt_number == 1
                    else [StepLifecycleState.ESCALATION_PENDING]
                )
                _advance_history(history, StepLifecycleState.READY)
                _advance_history(history, StepLifecycleState.RUNNING)

                step_input = StepInputPayload(
                    run_id=workflow_input.run_id,
                    workflow_kind=workflow.workflow_kind,
                    step_id=step.step_id,
                    step_kind=step.kind,
                    attempt_number=attempt_number,
                    query=workflow_input.query,
                    upstream_outputs={
                        dep_id: upstream_outputs[dep_id] for dep_id in step.depends_on
                    },
                )

                output: StepOutputPayload | None = None
                inference_result: InferenceResult | None = None
                validation: StepValidationResult | None = None
                execution_error: ExecutionError | None = None
                runtime_failure_message: str | None = None
                routing_decision: RoutingDecision | None = None
                cost_summary: dict[str, Any] | None = None
                routing_halt_outcome: TaskTerminalOutcome | None = None
                routing_halt_reason: str | None = None
                executor_kind: Literal["llm", "tool"] = (
                    "llm" if is_llm_step_kind(step.kind) else "tool"
                )
                model_tag: str | None = None

                if is_llm_step_kind(step.kind):
                    if isinstance(active_router, AdaptiveStepRouter):
                        preview_prompt_tokens, preview_output_cap, evidence_count = (
                            self._extract_preview_metadata(step, step_input)
                        )

                        resident_tiers, residency_observed, probe_ns = observe_approved_residency(
                            self._llm_executor, self._config
                        )
                        elapsed_ms = (
                            prior_elapsed_ns + (perf_counter_ns() - run_start_ns)
                        ) / 1_000_000
                        remaining_latency_ms = max(
                            0.0, workflow_input.max_total_latency_ms - elapsed_ms
                        )
                        step_budget_obj = RoutingBudget(
                            remaining_attempts=max(0, attempt_budget - total_attempts_used),
                            remaining_escalations=max(0, escalation_budget - total_escalations),
                            remaining_latency_ms=remaining_latency_ms,
                            reserved_attempts=remaining_steps_after,
                            reserved_latency_ms=workflow_input.reserved_latency_ms,
                        )
                        routing_ctx = RoutingContext(
                            run_id=workflow_input.run_id,
                            workflow_kind=workflow.workflow_kind,
                            step_id=step.step_id,
                            step_kind=step.kind,
                            attempt_number=attempt_number,
                            prompt_token_estimate=preview_prompt_tokens,
                            escalated_from_tier=escalated_from_tier,
                            previous_validation_failure_category=prev_failure_category,
                            output_token_cap=preview_output_cap,
                            evidence_count=evidence_count,
                            schema_field_count=schema_field_count_for_step(step.kind),
                            regime=self._config.residency_regime,
                            resident_tiers=resident_tiers,
                            residency_observed=residency_observed,
                            budget=step_budget_obj,
                            escalation_allowed=(
                                active_router.allows_cascade_escalation and escalation_budget > 0
                            ),
                        )
                        eval_res = active_router.evaluate_step(routing_ctx, self._config)
                        cost_summary = eval_res.cost_selection.model_dump(mode="json")
                        if eval_res.decision is None:
                            routing_halt_outcome = (
                                eval_res.halt_outcome or TaskTerminalOutcome.FAILED
                            )
                            routing_halt_reason = (
                                eval_res.halt_reason
                                or "Strategy E halted without selecting a tier."
                            )
                        else:
                            routing_decision = eval_res.decision.model_copy(
                                update={
                                    "routing_wall_ns": eval_res.decision.routing_wall_ns + probe_ns
                                }
                            )
                    elif isinstance(active_router, AdaptiveRequestRouter):
                        preview_prompt_tokens, preview_output_cap, evidence_count = (
                            self._extract_preview_metadata(step, step_input)
                        )
                        elapsed_ms = (
                            prior_elapsed_ns + (perf_counter_ns() - run_start_ns)
                        ) / 1_000_000
                        remaining_latency_ms = max(
                            0.0, workflow_input.max_total_latency_ms - elapsed_ms
                        )
                        if cached_request_tier is None:
                            resident_tiers, residency_observed, probe_ns = (
                                observe_approved_residency(self._llm_executor, self._config)
                            )
                            future_steps = [
                                workflow.step_by_id(fut_id) for fut_id in topo_order[step_idx + 1 :]
                            ]
                            remaining_non_llm = sum(
                                1 for fs in future_steps if not is_llm_step_kind(fs.kind)
                            )
                            req_budget = RoutingBudget(
                                remaining_attempts=max(0, attempt_budget - total_attempts_used),
                                remaining_escalations=0,
                                remaining_latency_ms=remaining_latency_ms,
                                reserved_attempts=remaining_non_llm,
                                reserved_latency_ms=workflow_input.reserved_latency_ms,
                            )
                            req_contexts = [
                                RoutingContext(
                                    run_id=workflow_input.run_id,
                                    workflow_kind=workflow.workflow_kind,
                                    step_id=step.step_id,
                                    step_kind=step.kind,
                                    attempt_number=1,
                                    prompt_token_estimate=preview_prompt_tokens,
                                    output_token_cap=preview_output_cap,
                                    evidence_count=evidence_count,
                                    schema_field_count=schema_field_count_for_step(step.kind),
                                    regime=self._config.residency_regime,
                                    resident_tiers=resident_tiers,
                                    residency_observed=residency_observed,
                                    budget=req_budget,
                                    escalation_allowed=False,
                                )
                            ]
                            prior_llm_steps = 1
                            for fs in future_steps:
                                if is_llm_step_kind(fs.kind):
                                    future_prompt_est, fut_out_cap, fut_ev_count = (
                                        self._extract_future_preview_metadata(
                                            fs,
                                            workflow_input=workflow_input,
                                            completed_upstream_outputs=upstream_outputs,
                                            prior_llm_steps=prior_llm_steps,
                                        )
                                    )
                                    req_contexts.append(
                                        RoutingContext(
                                            run_id=workflow_input.run_id,
                                            workflow_kind=workflow.workflow_kind,
                                            step_id=fs.step_id,
                                            step_kind=fs.kind,
                                            attempt_number=1,
                                            prompt_token_estimate=future_prompt_est,
                                            output_token_cap=fut_out_cap or preview_output_cap,
                                            evidence_count=fut_ev_count,
                                            schema_field_count=schema_field_count_for_step(fs.kind),
                                            regime=self._config.residency_regime,
                                            resident_tiers=resident_tiers,
                                            residency_observed=residency_observed,
                                            budget=req_budget,
                                            escalation_allowed=False,
                                        )
                                    )
                                    prior_llm_steps += 1
                            eval_req = active_router.evaluate_request(
                                tuple(req_contexts), self._config
                            )
                            cost_summary = eval_req.cost_selection.model_dump(mode="json")
                            if eval_req.decision is None or eval_req.selected_tier is None:
                                routing_halt_outcome = (
                                    eval_req.halt_outcome or TaskTerminalOutcome.FAILED
                                )
                                routing_halt_reason = (
                                    eval_req.halt_reason
                                    or "Strategy F halted without selecting a tier."
                                )
                            else:
                                cached_request_tier = eval_req.selected_tier
                                routing_decision = eval_req.decision.model_copy(
                                    update={
                                        "routing_wall_ns": (
                                            eval_req.decision.routing_wall_ns + probe_ns
                                        )
                                    }
                                )
                        else:
                            if (
                                attempt_budget - total_attempts_used - remaining_steps_after < 1
                                or remaining_latency_ms <= workflow_input.reserved_latency_ms
                            ):
                                routing_halt_outcome = TaskTerminalOutcome.FAILED
                                routing_halt_reason = (
                                    f"Strategy F halted for step '{step.step_id}': "
                                    "cumulative latency or attempt budget exhausted."
                                )
                                cost_summary = {
                                    "selected_tier": None,
                                    "estimates": [],
                                    "reason": routing_halt_reason,
                                }
                            else:
                                reuse_ctx = RoutingContext(
                                    run_id=workflow_input.run_id,
                                    workflow_kind=workflow.workflow_kind,
                                    step_id=step.step_id,
                                    step_kind=step.kind,
                                    attempt_number=1,
                                    prompt_token_estimate=preview_prompt_tokens,
                                    output_token_cap=preview_output_cap,
                                    evidence_count=evidence_count,
                                    schema_field_count=schema_field_count_for_step(step.kind),
                                    regime=self._config.residency_regime,
                                )
                                routing_decision = active_router.select_cached_step(
                                    reuse_ctx, self._config, tier=cached_request_tier
                                )
                    elif active_router is not None:
                        routing_ctx = RoutingContext(
                            run_id=workflow_input.run_id,
                            workflow_kind=workflow.workflow_kind,
                            step_id=step.step_id,
                            step_kind=step.kind,
                            attempt_number=attempt_number,
                            escalated_from_tier=escalated_from_tier,
                            previous_validation_failure_category=prev_failure_category,
                        )
                        routing_decision = active_router.select_model(routing_ctx, self._config)

                    if routing_halt_outcome is not None:
                        total_attempts_used += 1
                        halt_state = _advance_history(history, StepLifecycleState.FAILED)
                        assert routing_halt_reason is not None
                        halt_attempt = StepAttemptRecord(
                            attempt_number=attempt_number,
                            state_history=tuple(history),
                            final_state=halt_state,
                            executor_kind=executor_kind,
                            model_tag=None,
                            routing_decision=None,
                            cost_summary=cost_summary,
                            inference_result=None,
                            output=None,
                            validator_passed=False,
                            validator_message=routing_halt_reason,
                            error=None,
                            duration_ns=max(1, perf_counter_ns() - step_start_ns),
                        )
                        step_attempts.append(halt_attempt)
                        step_records[step_id] = StepExecutionRecord(
                            step_id=step.step_id,
                            step_kind=step.kind,
                            state=halt_state,
                            attempts=tuple(step_attempts),
                            final_output=None,
                        )
                        if step_id not in execution_order:
                            execution_order.append(step_id)
                        final_state = self._build_completed_state(
                            workflow=workflow,
                            workflow_input=workflow_input,
                            plan_hash=plan_hash,
                            outcome=routing_halt_outcome,
                            reason=routing_halt_reason,
                            step_records=step_records,
                            execution_order=execution_order,
                            run_start_ns=run_start_ns,
                            routing_strategy=routing_strategy,
                            effective_fixed_tier=effective_fixed_tier,
                            total_routing_wall_ns=total_routing_wall_ns,
                            total_escalations=total_escalations,
                            prior_elapsed_ns=prior_elapsed_ns,
                        )
                        self._persist_checkpoint(
                            checkpoint_store=checkpoint_store,
                            workflow_input=workflow_input,
                            state=final_state,
                            corpus_hash=corpus_hash,
                            cached_request_tier=cached_request_tier,
                            pending_escalation_category=None,
                            prior_elapsed_ns=prior_elapsed_ns,
                            run_start_ns=run_start_ns,
                            step_budget=step_budget,
                            attempt_budget=attempt_budget,
                            escalation_budget=escalation_budget,
                            on_checkpoint_saved=on_checkpoint_saved,
                        )
                        return final_state

                    if routing_decision is not None:
                        expected_model = self._config.model_for_tier(routing_decision.selected_tier)
                        if (
                            routing_decision.strategy_id != routing_strategy
                            or routing_decision.step_id != step.step_id
                            or routing_decision.step_kind != step.kind
                            or routing_decision.selected_model_tag != expected_model.tag
                        ):
                            raise ValueError(
                                f"Router returned inconsistent decision for step '{step.step_id}'."
                            )
                        total_routing_wall_ns += routing_decision.routing_wall_ns
                        target_model = expected_model
                    else:
                        assert effective_fixed_tier is not None
                        target_model = self._config.model_for_tier(effective_fixed_tier)
                    model_tag = target_model.tag

                    try:
                        request = self._prompt_builder(step, step_input, target_model)
                    except Exception as exc:
                        runtime_failure_message = (
                            f"Prompt builder raised exception for step '{step.step_id}': {exc}"
                        )
                    else:
                        if request.model != target_model:
                            runtime_failure_message = (
                                f"Model escalation prohibited: expected {target_model.tag}, "
                                f"got {request.model.tag}."
                            )
                        else:
                            try:
                                inference_result = self._llm_executor.execute(request)
                            except Exception as exc:
                                execution_error = ExecutionError(
                                    kind=ExecutionErrorKind.TRANSPORT_ERROR,
                                    message=f"Executor raised unexpected exception: {exc}",
                                    retryable=False,
                                )
                            else:
                                if inference_result.status != ExecutionStatus.SUCCEEDED:
                                    execution_error = inference_result.error or ExecutionError(
                                        kind=ExecutionErrorKind.TRANSPORT_ERROR,
                                        message=(
                                            f"Inference returned status={inference_result.status} "
                                            "without error details."
                                        ),
                                        retryable=False,
                                    )
                                elif (
                                    inference_result.model_tag != target_model.tag
                                    or inference_result.expected_digest != target_model.digest
                                    or inference_result.step_id != step.step_id
                                ):
                                    execution_error = ExecutionError(
                                        kind=ExecutionErrorKind.MODEL_UNAVAILABLE,
                                        message=(
                                            "Executor identity mismatch for "
                                            f"step '{step.step_id}': "
                                            f"routed {target_model.tag} "
                                            f"({target_model.digest[:12]}), "
                                            f"executed {inference_result.model_tag} "
                                            f"({inference_result.expected_digest[:12]})."
                                        ),
                                        retryable=False,
                                    )
                                    inference_result = None
                                else:
                                    output = StepOutputPayload(
                                        step_id=step.step_id,
                                        step_kind=step.kind,
                                        data={"text": inference_result.output_text or ""},
                                        raw_text=inference_result.output_text,
                                    )
                else:
                    try:
                        output = self._tool_runner.run_step(step, step_input)
                    except Exception as exc:
                        runtime_failure_message = (
                            f"Tool runner raised exception for step '{step.step_id}': {exc}"
                        )
                    else:
                        if output.step_id != step.step_id or output.step_kind != step.kind:
                            runtime_failure_message = (
                                f"Tool output mismatch for '{step.step_id}': "
                                f"got step_id='{output.step_id}', step_kind={output.step_kind}."
                            )
                            output = None

                if execution_error is None and runtime_failure_message is None:
                    assert output is not None
                    _advance_history(history, StepLifecycleState.VALIDATING)
                    try:
                        validation = self._validator.validate(step, step_input, output)
                    except Exception as exc:
                        runtime_failure_message = (
                            f"Validator raised exception for step '{step.step_id}': {exc}"
                        )
                    else:
                        if validation.normalized_data is not None:
                            output = output.model_copy(
                                update={"data": dict(validation.normalized_data)}
                            )

                total_attempts_used += 1

                failed_during_validation = validation is not None and (
                    not validation.valid
                    or validation.evidence_missing
                    or validation.policy_denied
                    or (output is not None and (output.evidence_missing or output.policy_denied))
                )

                if (
                    execution_error is not None
                    or runtime_failure_message is not None
                    or failed_during_validation
                ):
                    failure_cat = _resolve_failure_category(validation)
                    cat_eligible = (
                        failure_cat is None or failure_cat in ESCALATION_ELIGIBLE_CATEGORIES
                    )
                    router_can_escalate = (
                        active_router is not None
                        and active_router.strategy_id in (RoutingStrategyId.D, RoutingStrategyId.E)
                        and active_router.allows_cascade_escalation
                    )
                    base_escalation_eligible = (
                        router_can_escalate
                        and is_llm_step_kind(step.kind)
                        and execution_error is None
                        and runtime_failure_message is None
                        and validation is not None
                        and not validation.policy_denied
                        and not validation.evidence_missing
                        and (
                            output is None
                            or (not output.policy_denied and not output.evidence_missing)
                        )
                        and cat_eligible
                        and attempt_number == 1
                        and attempt_number < step.max_attempts
                        and routing_decision is not None
                        and routing_decision.selected_tier == ModelTier.SMALL
                    )
                    within_escalation_budget = total_escalations < escalation_budget
                    within_attempt_budget = (
                        total_attempts_used + 1 + remaining_steps_after <= attempt_budget
                    )

                    if (
                        base_escalation_eligible
                        and within_escalation_budget
                        and within_attempt_budget
                    ):
                        esc_state = _advance_history(history, StepLifecycleState.ESCALATION_PENDING)
                        assert validation is not None
                        esc_attempt = StepAttemptRecord(
                            attempt_number=attempt_number,
                            state_history=tuple(history),
                            final_state=esc_state,
                            executor_kind=executor_kind,
                            model_tag=model_tag,
                            routing_decision=routing_decision,
                            cost_summary=cost_summary,
                            inference_result=inference_result,
                            output=output,
                            validator_passed=validation.valid,
                            validator_message=validation.reason,
                            error=None,
                            duration_ns=max(1, perf_counter_ns() - step_start_ns),
                        )
                        step_attempts.append(esc_attempt)
                        total_escalations += 1
                        escalated_from_tier = ModelTier.SMALL
                        prev_failure_category = (
                            failure_cat if failure_cat in ESCALATION_ELIGIBLE_CATEGORIES else None
                        )
                        if step_id not in execution_order:
                            execution_order.append(step_id)
                        step_records[step_id] = StepExecutionRecord(
                            step_id=step.step_id,
                            step_kind=step.kind,
                            state=esc_state,
                            attempts=tuple(step_attempts),
                            final_output=None,
                        )
                        if checkpoint_store is not None:
                            esc_run_state = WorkflowExecutionState(
                                run_id=workflow_input.run_id,
                                workflow_kind=workflow.workflow_kind,
                                plan_hash=plan_hash,
                                lifecycle_state=WorkflowLifecycleState.RUNNING,
                                terminal_outcome=None,
                                terminal_reason=None,
                                routing_strategy=routing_strategy,
                                fixed_model_tier=effective_fixed_tier,
                                step_states=step_records,
                                execution_order=tuple(execution_order),
                                total_steps_executed=len(execution_order),
                                total_wall_ns=(
                                    prior_elapsed_ns + max(1, perf_counter_ns() - run_start_ns)
                                ),
                                total_routing_wall_ns=total_routing_wall_ns,
                                total_escalations=total_escalations,
                            )
                            self._persist_checkpoint(
                                checkpoint_store=checkpoint_store,
                                workflow_input=workflow_input,
                                state=esc_run_state,
                                corpus_hash=corpus_hash,
                                cached_request_tier=cached_request_tier,
                                pending_escalation_category=prev_failure_category,
                                prior_elapsed_ns=prior_elapsed_ns,
                                run_start_ns=run_start_ns,
                                step_budget=step_budget,
                                attempt_budget=attempt_budget,
                                escalation_budget=escalation_budget,
                                on_checkpoint_saved=on_checkpoint_saved,
                            )
                        attempt_number = 2
                        continue

                    final_step_state = _advance_history(history, StepLifecycleState.FAILED)
                    outcome, reason = _classify_non_success_outcome(
                        step, output, validation, execution_error, runtime_failure_message
                    )
                    if base_escalation_eligible and not within_escalation_budget:
                        reason = (
                            f"Escalation budget exhausted (escalations={total_escalations}/"
                            f"{escalation_budget}) for step '{step.step_id}': {reason}"
                        )
                    elif base_escalation_eligible and not within_attempt_budget:
                        reason = (
                            f"Cumulative workflow attempt budget exhausted before escalating step "
                            f"'{step.step_id}' (attempts={total_attempts_used}/{attempt_budget}): "
                            f"{reason}"
                        )
                    if runtime_failure_message is not None:
                        validator_msg: str | None = runtime_failure_message
                    elif (
                        validation is not None
                        and validation.valid
                        and outcome in (TaskTerminalOutcome.ABSTAIN, TaskTerminalOutcome.REFUSE)
                    ):
                        validator_msg = reason
                    else:
                        validator_msg = validation.reason if validation is not None else None
                    validator_ok: bool | None = (
                        False
                        if runtime_failure_message is not None
                        else (validation.valid if validation is not None else None)
                    )
                    attempt_record = StepAttemptRecord(
                        attempt_number=attempt_number,
                        state_history=tuple(history),
                        final_state=final_step_state,
                        executor_kind=executor_kind,
                        model_tag=model_tag,
                        routing_decision=routing_decision,
                        cost_summary=cost_summary,
                        inference_result=inference_result,
                        output=output,
                        validator_passed=validator_ok,
                        validator_message=validator_msg,
                        error=execution_error,
                        duration_ns=max(1, perf_counter_ns() - step_start_ns),
                    )
                    step_attempts.append(attempt_record)
                    step_records[step_id] = StepExecutionRecord(
                        step_id=step.step_id,
                        step_kind=step.kind,
                        state=final_step_state,
                        attempts=tuple(step_attempts),
                        final_output=None,
                    )
                    if step_id not in execution_order:
                        execution_order.append(step_id)
                    final_state = self._build_completed_state(
                        workflow=workflow,
                        workflow_input=workflow_input,
                        plan_hash=plan_hash,
                        outcome=outcome,
                        reason=reason,
                        step_records=step_records,
                        execution_order=execution_order,
                        run_start_ns=run_start_ns,
                        routing_strategy=routing_strategy,
                        effective_fixed_tier=effective_fixed_tier,
                        total_routing_wall_ns=total_routing_wall_ns,
                        total_escalations=total_escalations,
                        prior_elapsed_ns=prior_elapsed_ns,
                    )
                    self._persist_checkpoint(
                        checkpoint_store=checkpoint_store,
                        workflow_input=workflow_input,
                        state=final_state,
                        corpus_hash=corpus_hash,
                        cached_request_tier=cached_request_tier,
                        pending_escalation_category=None,
                        prior_elapsed_ns=prior_elapsed_ns,
                        run_start_ns=run_start_ns,
                        step_budget=step_budget,
                        attempt_budget=attempt_budget,
                        escalation_budget=escalation_budget,
                        on_checkpoint_saved=on_checkpoint_saved,
                    )
                    return final_state

                assert output is not None and validation is not None
                final_step_state = _advance_history(history, StepLifecycleState.SUCCEEDED)
                attempt_record = StepAttemptRecord(
                    attempt_number=attempt_number,
                    state_history=tuple(history),
                    final_state=final_step_state,
                    executor_kind=executor_kind,
                    model_tag=model_tag,
                    routing_decision=routing_decision,
                    cost_summary=cost_summary,
                    inference_result=inference_result,
                    output=output,
                    validator_passed=True,
                    validator_message=validation.reason,
                    error=None,
                    duration_ns=max(1, perf_counter_ns() - step_start_ns),
                )
                step_attempts.append(attempt_record)
                step_records[step_id] = StepExecutionRecord(
                    step_id=step.step_id,
                    step_kind=step.kind,
                    state=final_step_state,
                    attempts=tuple(step_attempts),
                    final_output=output,
                )
                if step_id not in execution_order:
                    execution_order.append(step_id)
                succeeded_steps.add(step_id)
                upstream_outputs[step_id] = {
                    "step_kind": str(step.kind),
                    "data": dict(output.data),
                    "raw_text": output.raw_text,
                }
                if checkpoint_store is not None and step_idx + 1 < len(topo_order):
                    step_run_state = WorkflowExecutionState(
                        run_id=workflow_input.run_id,
                        workflow_kind=workflow.workflow_kind,
                        plan_hash=plan_hash,
                        lifecycle_state=WorkflowLifecycleState.RUNNING,
                        terminal_outcome=None,
                        terminal_reason=None,
                        routing_strategy=routing_strategy,
                        fixed_model_tier=effective_fixed_tier,
                        step_states=step_records,
                        execution_order=tuple(execution_order),
                        total_steps_executed=len(execution_order),
                        total_wall_ns=(prior_elapsed_ns + max(1, perf_counter_ns() - run_start_ns)),
                        total_routing_wall_ns=total_routing_wall_ns,
                        total_escalations=total_escalations,
                    )
                    self._persist_checkpoint(
                        checkpoint_store=checkpoint_store,
                        workflow_input=workflow_input,
                        state=step_run_state,
                        corpus_hash=corpus_hash,
                        cached_request_tier=cached_request_tier,
                        pending_escalation_category=None,
                        prior_elapsed_ns=prior_elapsed_ns,
                        run_start_ns=run_start_ns,
                        step_budget=step_budget,
                        attempt_budget=attempt_budget,
                        escalation_budget=escalation_budget,
                        on_checkpoint_saved=on_checkpoint_saved,
                    )
                break

        final_state = self._build_completed_state(
            workflow=workflow,
            workflow_input=workflow_input,
            plan_hash=plan_hash,
            outcome=TaskTerminalOutcome.ANSWER,
            reason="All workflow steps completed and validated.",
            step_records=step_records,
            execution_order=execution_order,
            run_start_ns=run_start_ns,
            routing_strategy=routing_strategy,
            effective_fixed_tier=effective_fixed_tier,
            total_routing_wall_ns=total_routing_wall_ns,
            total_escalations=total_escalations,
            prior_elapsed_ns=prior_elapsed_ns,
        )
        self._persist_checkpoint(
            checkpoint_store=checkpoint_store,
            workflow_input=workflow_input,
            state=final_state,
            corpus_hash=corpus_hash,
            cached_request_tier=cached_request_tier,
            pending_escalation_category=None,
            prior_elapsed_ns=prior_elapsed_ns,
            run_start_ns=run_start_ns,
            step_budget=step_budget,
            attempt_budget=attempt_budget,
            escalation_budget=escalation_budget,
            on_checkpoint_saved=on_checkpoint_saved,
        )
        return final_state


__all__ = [
    "PromptBuilder",
    "SequentialWorkflowRuntime",
    "StepValidationResult",
    "StepValidator",
    "ToolStepRunner",
    "default_prompt_builder",
]
