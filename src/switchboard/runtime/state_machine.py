"""Deterministic sequential workflow state machine for Stage 2A."""

from __future__ import annotations

import json
from collections.abc import Callable
from time import perf_counter_ns
from typing import Any, Protocol

from pydantic import Field, StrictBool

from switchboard.config import SwitchboardConfig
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
from switchboard.router.contracts import RoutingContext, StepRouter
from switchboard.router.strategies import build_router


class StepValidationResult(StrictContractModel):
    """Typed result returned by an injected step validator."""

    valid: StrictBool
    reason: str = Field(min_length=1, max_length=512)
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
            total_wall_ns=max(1, perf_counter_ns() - run_start_ns),
            total_routing_wall_ns=total_routing_wall_ns,
        )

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
    ) -> WorkflowExecutionState:
        """Execute a workflow from start to a terminal outcome without retries or escalation."""
        if workflow.workflow_kind != workflow_input.workflow_kind:
            msg = (
                f"Workflow kind mismatch: definition is {workflow.workflow_kind}, "
                f"input is {workflow_input.workflow_kind}."
            )
            raise ValueError(msg)

        run_start_ns = perf_counter_ns()
        plan_hash = workflow.canonical_plan_hash()
        topo_order = workflow.topological_order()
        active_router, routing_strategy, effective_fixed_tier = self._resolve_active_router(
            workflow_input
        )
        total_routing_wall_ns = 0

        step_records: dict[str, StepExecutionRecord] = {
            step_id: StepExecutionRecord(
                step_id=step_id,
                step_kind=workflow.step_by_id(step_id).kind,
                state=StepLifecycleState.PENDING,
            )
            for step_id in topo_order
        }

        if not workflow_input.policy_allowed:
            reason = workflow_input.refusal_reason or "Request refused by workflow policy gate."
            return self._build_completed_state(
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
            )

        step_budget = min(workflow_input.max_total_steps, MAX_WORKFLOW_STEPS)
        attempt_budget = min(workflow_input.max_total_attempts, MAX_TOTAL_WORKFLOW_ATTEMPTS)
        if len(topo_order) > step_budget:
            return self._build_completed_state(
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
            )
        if len(topo_order) > attempt_budget:
            return self._build_completed_state(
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
            )

        execution_order: list[str] = []
        upstream_outputs: dict[str, dict[str, Any]] = {}
        succeeded_steps: set[str] = set()

        for total_attempts_so_far, step_id in enumerate(topo_order):
            step = workflow.step_by_id(step_id)
            unmet = [dep for dep in step.depends_on if dep not in succeeded_steps]
            if unmet:
                return self._build_completed_state(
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
                )
            if len(execution_order) >= step_budget or total_attempts_so_far >= attempt_budget:
                return self._build_completed_state(
                    workflow=workflow,
                    workflow_input=workflow_input,
                    plan_hash=plan_hash,
                    outcome=TaskTerminalOutcome.FAILED,
                    reason=(
                        f"Cumulative workflow budget exhausted "
                        f"(steps={len(execution_order)}/{step_budget}, "
                        f"attempts={total_attempts_so_far}/{attempt_budget})."
                    ),
                    step_records=step_records,
                    execution_order=execution_order,
                    run_start_ns=run_start_ns,
                    routing_strategy=routing_strategy,
                    effective_fixed_tier=effective_fixed_tier,
                    total_routing_wall_ns=total_routing_wall_ns,
                )

            attempt_number = 1  # Stage 2A prohibits implicit retries or escalation.
            step_start_ns = perf_counter_ns()
            history: list[StepLifecycleState] = [StepLifecycleState.PENDING]
            _advance_history(history, StepLifecycleState.READY)
            _advance_history(history, StepLifecycleState.RUNNING)

            step_input = StepInputPayload(
                run_id=workflow_input.run_id,
                workflow_kind=workflow.workflow_kind,
                step_id=step.step_id,
                step_kind=step.kind,
                attempt_number=attempt_number,
                query=workflow_input.query,
                upstream_outputs={dep_id: upstream_outputs[dep_id] for dep_id in step.depends_on},
            )

            output: StepOutputPayload | None = None
            inference_result: InferenceResult | None = None
            validation: StepValidationResult | None = None
            execution_error: ExecutionError | None = None
            runtime_failure_message: str | None = None
            routing_decision: RoutingDecision | None = None
            executor_kind = "llm" if is_llm_step_kind(step.kind) else "tool"
            model_tag: str | None = None

            if is_llm_step_kind(step.kind):
                if active_router is not None:
                    routing_ctx = RoutingContext(
                        run_id=workflow_input.run_id,
                        workflow_kind=workflow.workflow_kind,
                        step_id=step.step_id,
                        step_kind=step.kind,
                        attempt_number=attempt_number,
                    )
                    routing_decision = active_router.select_model(routing_ctx, self._config)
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
                                        f"Executor identity mismatch for step '{step.step_id}': "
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
                final_step_state = _advance_history(history, StepLifecycleState.FAILED)
                outcome, reason = _classify_non_success_outcome(
                    step, output, validation, execution_error, runtime_failure_message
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
                    inference_result=inference_result,
                    output=output,
                    validator_passed=validator_ok,
                    validator_message=validator_msg,
                    error=execution_error,
                    duration_ns=max(1, perf_counter_ns() - step_start_ns),
                )
                step_records[step_id] = StepExecutionRecord(
                    step_id=step.step_id,
                    step_kind=step.kind,
                    state=final_step_state,
                    attempts=(attempt_record,),
                    final_output=None,
                )
                execution_order.append(step_id)
                return self._build_completed_state(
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
                )

            assert output is not None and validation is not None
            final_step_state = _advance_history(history, StepLifecycleState.SUCCEEDED)
            attempt_record = StepAttemptRecord(
                attempt_number=attempt_number,
                state_history=tuple(history),
                final_state=final_step_state,
                executor_kind=executor_kind,
                model_tag=model_tag,
                routing_decision=routing_decision,
                inference_result=inference_result,
                output=output,
                validator_passed=True,
                validator_message=validation.reason,
                error=None,
                duration_ns=max(1, perf_counter_ns() - step_start_ns),
            )
            step_records[step_id] = StepExecutionRecord(
                step_id=step.step_id,
                step_kind=step.kind,
                state=final_step_state,
                attempts=(attempt_record,),
                final_output=output,
            )
            execution_order.append(step_id)
            succeeded_steps.add(step_id)
            upstream_outputs[step_id] = {
                "step_kind": str(step.kind),
                "data": dict(output.data),
                "raw_text": output.raw_text,
            }

        return self._build_completed_state(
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
        )


__all__ = [
    "PromptBuilder",
    "SequentialWorkflowRuntime",
    "StepValidationResult",
    "StepValidator",
    "ToolStepRunner",
    "default_prompt_builder",
]
