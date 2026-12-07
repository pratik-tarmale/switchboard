"""Strict Pydantic v2 workflow graph, step, attempt, and state contracts."""

from __future__ import annotations

import hashlib
import re
from collections import deque
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator

from switchboard.contracts import (
    ExecutionError,
    InferenceResult,
    ModelTier,
    RoutingStrategyId,
    StrictContractModel,
    TaskTerminalOutcome,
)

MAX_WORKFLOW_STEPS = 6
MAX_STEP_ATTEMPTS = 3
MAX_TOTAL_WORKFLOW_ATTEMPTS = MAX_WORKFLOW_STEPS * MAX_STEP_ATTEMPTS
_STEP_ID_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


class WorkflowKind(StrEnum):
    """Supported Switchboard v3 benchmark workflows."""

    W1 = "W1"
    W2 = "W2"


class StepKind(StrEnum):
    """Allowlisted step types across W1 and W2 templates."""

    RETRIEVAL = "retrieval"
    LLM_EXTRACT = "llm_extract"
    CALCULATOR = "calculator"
    LLM_DRAFT = "llm_draft"
    LLM_QA = "llm_qa"
    LLM_SUMMARY = "llm_summary"
    VALIDATE = "validate"


_LLM_STEP_KINDS = frozenset(
    {
        StepKind.LLM_EXTRACT,
        StepKind.LLM_DRAFT,
        StepKind.LLM_QA,
        StepKind.LLM_SUMMARY,
    }
)

_ALLOWED_KINDS_BY_WORKFLOW: dict[WorkflowKind, frozenset[StepKind]] = {
    WorkflowKind.W1: frozenset(
        {
            StepKind.RETRIEVAL,
            StepKind.LLM_EXTRACT,
            StepKind.CALCULATOR,
            StepKind.LLM_DRAFT,
            StepKind.VALIDATE,
        }
    ),
    WorkflowKind.W2: frozenset(
        {
            StepKind.RETRIEVAL,
            StepKind.LLM_QA,
            StepKind.LLM_SUMMARY,
            StepKind.VALIDATE,
        }
    ),
}

_REQUIRED_KINDS_BY_WORKFLOW: dict[WorkflowKind, frozenset[StepKind]] = _ALLOWED_KINDS_BY_WORKFLOW

_REQUIRED_ANCESTORS_BY_WORKFLOW: dict[WorkflowKind, dict[StepKind, frozenset[StepKind]]] = {
    WorkflowKind.W1: {
        StepKind.LLM_EXTRACT: frozenset({StepKind.RETRIEVAL}),
        StepKind.CALCULATOR: frozenset({StepKind.RETRIEVAL, StepKind.LLM_EXTRACT}),
        StepKind.LLM_DRAFT: frozenset(
            {StepKind.RETRIEVAL, StepKind.LLM_EXTRACT, StepKind.CALCULATOR}
        ),
        StepKind.VALIDATE: frozenset(
            {StepKind.RETRIEVAL, StepKind.LLM_EXTRACT, StepKind.CALCULATOR, StepKind.LLM_DRAFT}
        ),
    },
    WorkflowKind.W2: {
        StepKind.LLM_QA: frozenset({StepKind.RETRIEVAL}),
        StepKind.LLM_SUMMARY: frozenset({StepKind.RETRIEVAL, StepKind.LLM_QA}),
        StepKind.VALIDATE: frozenset({StepKind.RETRIEVAL, StepKind.LLM_QA, StepKind.LLM_SUMMARY}),
    },
}


def is_llm_step_kind(kind: StepKind) -> bool:
    """Return True if ``kind`` requires an LLM executor rather than a deterministic tool."""
    return kind in _LLM_STEP_KINDS


class StepLifecycleState(StrEnum):
    """Explicit step states from Section 6 of the Switchboard v3 specification."""

    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    VALIDATING = "VALIDATING"
    SUCCEEDED = "SUCCEEDED"
    RETRYABLE = "RETRYABLE"
    ESCALATION_PENDING = "ESCALATION_PENDING"
    FAILED = "FAILED"


class WorkflowLifecycleState(StrEnum):
    """Top-level workflow execution status."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"


LEGAL_STEP_TRANSITIONS: dict[StepLifecycleState, frozenset[StepLifecycleState]] = {
    StepLifecycleState.PENDING: frozenset({StepLifecycleState.READY, StepLifecycleState.FAILED}),
    StepLifecycleState.READY: frozenset({StepLifecycleState.RUNNING, StepLifecycleState.FAILED}),
    StepLifecycleState.RUNNING: frozenset(
        {
            StepLifecycleState.VALIDATING,
            StepLifecycleState.RETRYABLE,
            StepLifecycleState.ESCALATION_PENDING,
            StepLifecycleState.FAILED,
        }
    ),
    StepLifecycleState.VALIDATING: frozenset(
        {
            StepLifecycleState.SUCCEEDED,
            StepLifecycleState.RETRYABLE,
            StepLifecycleState.ESCALATION_PENDING,
            StepLifecycleState.FAILED,
        }
    ),
    StepLifecycleState.RETRYABLE: frozenset({StepLifecycleState.READY, StepLifecycleState.FAILED}),
    StepLifecycleState.ESCALATION_PENDING: frozenset(
        {StepLifecycleState.READY, StepLifecycleState.FAILED}
    ),
    StepLifecycleState.SUCCEEDED: frozenset(),
    StepLifecycleState.FAILED: frozenset(),
}


def validate_step_transition(current: StepLifecycleState, target: StepLifecycleState) -> None:
    """Validate that ``current -> target`` is an explicit legal state transition."""
    allowed = LEGAL_STEP_TRANSITIONS[current]
    if target not in allowed:
        raise ValueError(
            f"illegal step transition: {current.value} -> {target.value} "
            f"(allowed: {sorted(s.value for s in allowed)})"
        )


class WorkflowStepSpec(StrictContractModel):
    """Immutable definition of one DAG step inside W1 or W2."""

    step_id: str = Field(min_length=1, max_length=32)
    kind: StepKind
    description: str = Field(min_length=1, max_length=240)
    depends_on: tuple[str, ...] = ()
    max_attempts: StrictInt = Field(default=1, ge=1, le=3)

    @field_validator("step_id")
    @classmethod
    def _validate_step_id(cls, value: str) -> str:
        if not _STEP_ID_RE.match(value):
            raise ValueError("step_id must match ^[a-z0-9_-]{1,32}$")
        return value

    @field_validator("depends_on")
    @classmethod
    def _validate_unique_dependencies(cls, deps: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(deps)) != len(deps):
            raise ValueError("depends_on cannot contain duplicate step IDs")
        for dep in deps:
            if not _STEP_ID_RE.match(dep):
                raise ValueError(f"invalid dependency step_id: {dep!r}")
        return deps


class WorkflowDefinition(StrictContractModel):
    """Bounded, acyclic workflow DAG for W1 or W2."""

    workflow_kind: WorkflowKind
    template_version: str = Field(default="v1", min_length=1, max_length=32)
    steps: tuple[WorkflowStepSpec, ...] = Field(min_length=1, max_length=MAX_WORKFLOW_STEPS)

    @model_validator(mode="after")
    def _validate_dag_and_template(self) -> WorkflowDefinition:
        step_ids: list[str] = []
        seen: set[str] = set()
        allowed_kinds = _ALLOWED_KINDS_BY_WORKFLOW[self.workflow_kind]
        required_kinds = _REQUIRED_KINDS_BY_WORKFLOW[self.workflow_kind]
        present_kinds: set[StepKind] = set()
        steps_by_id: dict[str, WorkflowStepSpec] = {}

        for step in self.steps:
            if step.step_id in seen:
                raise ValueError(f"duplicate step_id in workflow: {step.step_id!r}")
            if step.kind not in allowed_kinds:
                raise ValueError(
                    f"step '{step.step_id}' has kind '{step.kind.value}' which is not allowed "
                    f"in {self.workflow_kind.value}"
                )
            seen.add(step.step_id)
            step_ids.append(step.step_id)
            present_kinds.add(step.kind)
            steps_by_id[step.step_id] = step

        for step in self.steps:
            for dep in step.depends_on:
                if dep == step.step_id:
                    raise ValueError(f"step '{step.step_id}' cannot depend on itself")
                if dep not in seen:
                    raise ValueError(f"step '{step.step_id}' depends on unknown step '{dep}'")
                if steps_by_id[dep].kind == StepKind.VALIDATE:
                    raise ValueError(
                        f"step '{step.step_id}' cannot depend on terminal VALIDATE step '{dep}'"
                    )
            if step.kind == StepKind.RETRIEVAL and step.depends_on:
                raise ValueError(f"retrieval step '{step.step_id}' cannot have dependencies")

        # Verify acyclicity using Kahn's topological sort.
        order = self._compute_topological_order()
        if len(order) != len(step_ids):
            raise ValueError("workflow graph contains a dependency cycle")

        missing_kinds = sorted(k.value for k in (required_kinds - present_kinds))
        if missing_kinds:
            raise ValueError(
                f"{self.workflow_kind.value} workflow missing mandatory step kinds: {missing_kinds}"
            )

        # Enforce transitive template dependencies across steps.
        ancestor_kinds: dict[str, set[StepKind]] = {}
        required_ancestors = _REQUIRED_ANCESTORS_BY_WORKFLOW[self.workflow_kind]
        for sid in order:
            step = steps_by_id[sid]
            collected: set[StepKind] = set()
            for dep in step.depends_on:
                collected.add(steps_by_id[dep].kind)
                collected.update(ancestor_kinds[dep])
            ancestor_kinds[sid] = collected

            needed = required_ancestors.get(step.kind, frozenset())
            missing_ancestors = sorted(k.value for k in (needed - collected))
            if missing_ancestors:
                raise ValueError(
                    f"step '{step.step_id}' ({step.kind.value}) missing required upstream "
                    f"dependencies: {missing_ancestors}"
                )

        return self

    def _compute_topological_order(self) -> tuple[str, ...]:
        decl_index = {step.step_id: idx for idx, step in enumerate(self.steps)}
        in_degree: dict[str, int] = {step.step_id: len(step.depends_on) for step in self.steps}
        dependents: dict[str, list[str]] = {step.step_id: [] for step in self.steps}
        for step in self.steps:
            for dep in step.depends_on:
                dependents[dep].append(step.step_id)

        ready: deque[str] = deque(
            sorted(
                (sid for sid, deg in in_degree.items() if deg == 0),
                key=lambda s: decl_index[s],
            )
        )
        ordered: list[str] = []
        while ready:
            current = ready.popleft()
            ordered.append(current)
            newly_ready: list[str] = []
            for child in dependents[current]:
                in_degree[child] -= 1
                if in_degree[child] == 0:
                    newly_ready.append(child)
            if newly_ready:
                combined = sorted(list(ready) + newly_ready, key=lambda s: decl_index[s])
                ready = deque(combined)
        return tuple(ordered)

    def topological_order(self) -> tuple[str, ...]:
        """Return deterministic execution ordering respecting all DAG dependencies."""
        return self._compute_topological_order()

    def step_by_id(self, step_id: str) -> WorkflowStepSpec:
        for step in self.steps:
            if step.step_id == step_id:
                return step
        raise KeyError(f"unknown step_id: {step_id!r}")

    def canonical_plan_hash(self) -> str:
        """Compute deterministic SHA-256 hash of this validated workflow plan."""
        return hashlib.sha256(self.model_dump_json().encode("utf-8")).hexdigest()


class WorkflowInput(StrictContractModel):
    """Typed request payload initiating a sequential workflow run."""

    run_id: str = Field(min_length=1, max_length=64)
    workflow_kind: WorkflowKind
    query: str = Field(min_length=1, max_length=4096)
    routing_strategy: RoutingStrategyId | None = None
    fixed_model_tier: ModelTier | None = None
    policy_allowed: StrictBool = Field(default=True)
    refusal_reason: str | None = None
    max_total_steps: StrictInt = Field(default=MAX_WORKFLOW_STEPS, ge=1, le=MAX_WORKFLOW_STEPS)
    max_total_attempts: StrictInt = Field(
        default=MAX_WORKFLOW_STEPS + 2,
        ge=1,
        le=MAX_TOTAL_WORKFLOW_ATTEMPTS,
    )
    max_escalations: StrictInt = Field(default=MAX_WORKFLOW_STEPS, ge=0, le=MAX_WORKFLOW_STEPS)
    max_total_latency_ms: StrictFloat = Field(default=120_000.0, gt=0.0, le=3_600_000.0)
    reserved_latency_ms: StrictFloat = Field(default=0.0, ge=0.0, le=3_600_000.0)

    @model_validator(mode="after")
    def _validate_policy_and_routing(self) -> WorkflowInput:
        if self.policy_allowed and self.refusal_reason is not None:
            raise ValueError("refusal_reason cannot be set when policy_allowed=True")

        if self.routing_strategy is None:
            if self.fixed_model_tier is None:
                object.__setattr__(self, "fixed_model_tier", ModelTier.SMALL)
        elif self.routing_strategy == RoutingStrategyId.A:
            if self.fixed_model_tier not in (None, ModelTier.SMALL):
                raise ValueError("Strategy A requires fixed_model_tier=ModelTier.SMALL")
            object.__setattr__(self, "fixed_model_tier", ModelTier.SMALL)
        elif self.routing_strategy == RoutingStrategyId.B:
            if self.fixed_model_tier not in (None, ModelTier.LARGE):
                raise ValueError("Strategy B requires fixed_model_tier=ModelTier.LARGE")
            object.__setattr__(self, "fixed_model_tier", ModelTier.LARGE)
        elif (
            self.routing_strategy
            in (
                RoutingStrategyId.C,
                RoutingStrategyId.D,
                RoutingStrategyId.E,
                RoutingStrategyId.F,
            )
            and self.fixed_model_tier is not None
        ):
            mode_label = (
                "request-level adaptive"
                if self.routing_strategy == RoutingStrategyId.F
                else "step-level"
            )
            raise ValueError(
                f"Strategy {self.routing_strategy.value} uses {mode_label} routing; "
                "fixed_model_tier must be None"
            )
        return self


class RoutingDecision(StrictContractModel):
    """Explicit, auditable record of one LLM-step model selection decision."""

    strategy_id: RoutingStrategyId
    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    selected_tier: ModelTier
    selected_model_tag: str = Field(min_length=1, max_length=128)
    rule_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=256)
    routing_wall_ns: StrictInt = Field(ge=0)

    @field_validator("step_id")
    @classmethod
    def _validate_step_id(cls, value: str) -> str:
        if not _STEP_ID_RE.match(value):
            raise ValueError(f"invalid step_id format: {value!r}")
        return value

    @field_validator("step_kind")
    @classmethod
    def _validate_llm_step_kind(cls, value: StepKind) -> StepKind:
        if not is_llm_step_kind(value):
            raise ValueError(
                f"deterministic tool step kind '{value.value}' cannot receive a routing decision"
            )
        return value

    @model_validator(mode="after")
    def _validate_strategy_tier(self) -> RoutingDecision:
        if self.strategy_id == RoutingStrategyId.A and self.selected_tier != ModelTier.SMALL:
            raise ValueError("Strategy A must select ModelTier.SMALL")
        if self.strategy_id == RoutingStrategyId.B and self.selected_tier != ModelTier.LARGE:
            raise ValueError("Strategy B must select ModelTier.LARGE")
        return self


class StepInputPayload(StrictContractModel):
    """Typed input handed to a step executor/tool runner."""

    run_id: str = Field(min_length=1, max_length=64)
    workflow_kind: WorkflowKind
    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    attempt_number: StrictInt = Field(ge=1)
    query: str = Field(min_length=1, max_length=4096)
    upstream_outputs: dict[str, dict[str, Any]] = Field(default_factory=dict)


class StepOutputPayload(StrictContractModel):
    """Typed output returned by a step executor/tool runner before or after validation."""

    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    data: dict[str, Any] = Field(default_factory=dict)
    raw_text: str | None = None
    evidence_missing: StrictBool = Field(default=False)
    policy_denied: StrictBool = Field(default=False)
    terminal_reason: str | None = None


class StepAttemptRecord(StrictContractModel):
    """Serializable trace of one execution attempt for a single step."""

    attempt_number: StrictInt = Field(ge=1, le=MAX_STEP_ATTEMPTS)
    state_history: tuple[StepLifecycleState, ...] = Field(min_length=1)
    final_state: StepLifecycleState
    executor_kind: Literal["llm", "tool"]
    model_tag: str | None = None
    routing_decision: RoutingDecision | None = None
    cost_summary: dict[str, Any] | None = None
    inference_result: InferenceResult | None = None
    output: StepOutputPayload | None = None
    validator_passed: StrictBool | None = None
    validator_message: str | None = None
    error: ExecutionError | None = None
    duration_ns: StrictInt = Field(ge=0)

    @model_validator(mode="after")
    def _validate_attempt_consistency(self) -> StepAttemptRecord:
        if self.state_history[-1] != self.final_state:
            raise ValueError("final_state must match the last entry in state_history")
        for cur, nxt in zip(self.state_history, self.state_history[1:], strict=False):
            validate_step_transition(cur, nxt)
        if self.executor_kind == "llm":
            routing_halted = (
                self.model_tag is None
                and self.final_state == StepLifecycleState.FAILED
                and self.inference_result is None
                and self.output is None
                and self.routing_decision is None
                and self.cost_summary is not None
                and self.cost_summary.get("selected_tier") is None
            )
            if self.model_tag is None and not routing_halted:
                raise ValueError("llm step attempt must record model_tag")
            if (
                self.routing_decision is not None
                and self.routing_decision.selected_model_tag != self.model_tag
            ):
                raise ValueError("routing_decision selected_model_tag must match attempt model_tag")
            if (
                self.inference_result is not None
                and self.inference_result.model_tag != self.model_tag
            ):
                raise ValueError("inference_result model_tag must match attempt model_tag")
        else:
            if self.model_tag is not None:
                raise ValueError("tool step attempt cannot record model_tag")
            if self.routing_decision is not None:
                raise ValueError("tool step attempt cannot record routing_decision")
            if self.cost_summary is not None:
                raise ValueError("tool step attempt cannot record cost_summary")
            if self.inference_result is not None:
                raise ValueError("tool step attempt cannot record inference_result")
        if self.final_state == StepLifecycleState.SUCCEEDED:
            if self.output is None:
                raise ValueError("SUCCEEDED attempt must record output")
            if self.validator_passed is not True:
                raise ValueError("SUCCEEDED attempt must have validator_passed=True")
            if self.error is not None:
                raise ValueError("SUCCEEDED attempt cannot have an execution error")
        return self


class StepExecutionRecord(StrictContractModel):
    """Serializable per-step state and attempts for checkpointing/resume."""

    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    state: StepLifecycleState
    attempts: tuple[StepAttemptRecord, ...] = Field(default=(), max_length=MAX_STEP_ATTEMPTS)
    final_output: StepOutputPayload | None = None

    @model_validator(mode="after")
    def _validate_step_record(self) -> StepExecutionRecord:
        for idx, attempt in enumerate(self.attempts, start=1):
            if attempt.attempt_number != idx:
                raise ValueError(
                    f"step '{self.step_id}' attempt_number must be contiguous 1..N "
                    f"(expected {idx}, got {attempt.attempt_number})"
                )
            if attempt.output is not None and (
                attempt.output.step_id != self.step_id or attempt.output.step_kind != self.step_kind
            ):
                raise ValueError(
                    f"attempt output mismatch for step '{self.step_id}' ({self.step_kind.value})"
                )
            if (
                attempt.inference_result is not None
                and attempt.inference_result.step_id != self.step_id
            ):
                raise ValueError(
                    f"attempt inference_result step_id mismatch for step '{self.step_id}'"
                )
            if attempt.routing_decision is not None and (
                attempt.routing_decision.step_id != self.step_id
                or attempt.routing_decision.step_kind != self.step_kind
            ):
                raise ValueError(
                    f"attempt routing_decision mismatch for step '{self.step_id}' "
                    f"({self.step_kind.value})"
                )

        if self.final_output is not None and (
            self.final_output.step_id != self.step_id
            or self.final_output.step_kind != self.step_kind
        ):
            raise ValueError(
                f"final_output mismatch for step '{self.step_id}' ({self.step_kind.value})"
            )

        if self.state == StepLifecycleState.PENDING:
            if self.attempts:
                raise ValueError("PENDING step cannot have attempts")
            if self.final_output is not None:
                raise ValueError("PENDING step cannot have final_output")
        else:
            if not self.attempts:
                raise ValueError(f"{self.state.value} step must record at least one attempt")
            if self.attempts[-1].final_state != self.state:
                raise ValueError("step state must match last attempt's final_state")

        if self.state == StepLifecycleState.SUCCEEDED and self.final_output is None:
            raise ValueError("SUCCEEDED step must record final_output")
        if self.state == StepLifecycleState.FAILED and self.final_output is not None:
            raise ValueError("FAILED step cannot record final_output")
        return self


class WorkflowExecutionState(StrictContractModel):
    """Serializable complete state of a sequential workflow run."""

    run_id: str = Field(min_length=1, max_length=64)
    workflow_kind: WorkflowKind
    plan_hash: str
    lifecycle_state: WorkflowLifecycleState
    terminal_outcome: TaskTerminalOutcome | None = None
    terminal_reason: str | None = None
    routing_strategy: RoutingStrategyId | None = None
    fixed_model_tier: ModelTier | None = None
    step_states: dict[str, StepExecutionRecord] = Field(min_length=1, max_length=MAX_WORKFLOW_STEPS)
    execution_order: tuple[str, ...] = ()
    total_steps_executed: StrictInt = Field(ge=0, le=MAX_WORKFLOW_STEPS)
    total_wall_ns: StrictInt = Field(ge=0)
    total_routing_wall_ns: StrictInt = Field(default=0, ge=0)
    total_escalations: StrictInt = Field(default=0, ge=0, le=MAX_WORKFLOW_STEPS)

    @field_validator("plan_hash")
    @classmethod
    def _validate_plan_hash(cls, value: str) -> str:
        normalized = value.lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("plan_hash must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _validate_workflow_state(self) -> WorkflowExecutionState:
        for sid, rec in self.step_states.items():
            if sid != rec.step_id:
                raise ValueError(
                    f"step_states key '{sid}' does not match record step_id '{rec.step_id}'"
                )

        if len(set(self.execution_order)) != len(self.execution_order):
            raise ValueError("execution_order cannot contain duplicate step IDs")

        if self.total_steps_executed != len(self.execution_order):
            raise ValueError(
                f"total_steps_executed ({self.total_steps_executed}) must match "
                f"len(execution_order) ({len(self.execution_order)})"
            )

        total_attempts = sum(len(rec.attempts) for rec in self.step_states.values())
        if total_attempts > MAX_TOTAL_WORKFLOW_ATTEMPTS:
            raise ValueError(
                f"total workflow attempts ({total_attempts}) exceeds bound "
                f"({MAX_TOTAL_WORKFLOW_ATTEMPTS})"
            )

        if self.routing_strategy is None:
            if self.fixed_model_tier is None:
                raise ValueError("fixed_model_tier is required when routing_strategy is None")
        elif self.routing_strategy == RoutingStrategyId.A:
            if self.fixed_model_tier != ModelTier.SMALL:
                raise ValueError("Strategy A requires fixed_model_tier=ModelTier.SMALL")
        elif self.routing_strategy == RoutingStrategyId.B:
            if self.fixed_model_tier != ModelTier.LARGE:
                raise ValueError("Strategy B requires fixed_model_tier=ModelTier.LARGE")
        elif (
            self.routing_strategy
            in (
                RoutingStrategyId.C,
                RoutingStrategyId.D,
                RoutingStrategyId.E,
                RoutingStrategyId.F,
            )
            and self.fixed_model_tier is not None
        ):
            mode_label = (
                "request-level adaptive"
                if self.routing_strategy == RoutingStrategyId.F
                else "step-level"
            )
            raise ValueError(
                f"Strategy {self.routing_strategy.value} uses {mode_label} routing; "
                "fixed_model_tier must be None"
            )

        recorded_routing_ns = 0
        observed_escalations = 0
        allow_escalation = self.routing_strategy in (RoutingStrategyId.D, RoutingStrategyId.E)
        for rec in self.step_states.values():
            step_esc_count = sum(
                1
                for att in rec.attempts
                if att.final_state == StepLifecycleState.ESCALATION_PENDING
            )
            if not allow_escalation and (len(rec.attempts) > 1 or step_esc_count > 0):
                raise ValueError(
                    "multiple attempts or ESCALATION_PENDING are allowed only under Strategies D/E"
                )
            if step_esc_count > 1 or len(rec.attempts) > 2:
                raise ValueError(
                    f"step '{rec.step_id}' exceeded bounded single escalation "
                    f"(attempts={len(rec.attempts)})"
                )
            if len(rec.attempts) == 2:
                first, second = rec.attempts[0], rec.attempts[1]
                if first.final_state != StepLifecycleState.ESCALATION_PENDING:
                    raise ValueError(
                        f"step '{rec.step_id}' attempt 1 must end in ESCALATION_PENDING"
                    )
                if (
                    first.routing_decision is None
                    or first.routing_decision.selected_tier != ModelTier.SMALL
                ):
                    raise ValueError(f"step '{rec.step_id}' initial cascade attempt must use SMALL")
                if second.routing_decision is not None:
                    if second.routing_decision.selected_tier != ModelTier.LARGE:
                        raise ValueError(f"step '{rec.step_id}' escalated attempt must use LARGE")
                elif not (
                    self.routing_strategy == RoutingStrategyId.E
                    and second.final_state == StepLifecycleState.FAILED
                    and second.model_tag is None
                    and second.cost_summary is not None
                    and second.cost_summary.get("selected_tier") is None
                ):
                    raise ValueError(f"step '{rec.step_id}' escalated attempt must use LARGE")
            observed_escalations += step_esc_count

            for attempt in rec.attempts:
                if attempt.routing_decision is not None:
                    if (
                        self.routing_strategy is not None
                        and attempt.routing_decision.strategy_id != self.routing_strategy
                    ):
                        raise ValueError(
                            f"attempt routing_decision strategy "
                            f"{attempt.routing_decision.strategy_id} "
                            f"contradicts workflow routing_strategy {self.routing_strategy}"
                        )
                    recorded_routing_ns += attempt.routing_decision.routing_wall_ns
                elif attempt.executor_kind == "llm" and self.routing_strategy is not None:
                    is_adaptive_halt = (
                        self.routing_strategy in (RoutingStrategyId.E, RoutingStrategyId.F)
                        and attempt.model_tag is None
                        and attempt.cost_summary is not None
                        and attempt.cost_summary.get("selected_tier") is None
                    )
                    if not is_adaptive_halt:
                        raise ValueError(
                            "LLM step attempt must record routing_decision when "
                            "routing_strategy is set"
                        )
        if self.total_escalations != observed_escalations:
            raise ValueError(
                f"total_escalations ({self.total_escalations}) must match observed escalations "
                f"({observed_escalations})"
            )
        if self.total_routing_wall_ns != recorded_routing_ns:
            raise ValueError(
                f"total_routing_wall_ns ({self.total_routing_wall_ns}) must match sum of attempt "
                f"routing_wall_ns ({recorded_routing_ns})"
            )

        executed_set = set(self.execution_order)
        for sid in self.execution_order:
            if sid not in self.step_states:
                raise ValueError(f"execution_order references unknown step '{sid}'")
            if self.step_states[sid].state == StepLifecycleState.PENDING:
                raise ValueError(f"executed step '{sid}' cannot remain PENDING")

        for sid, rec in self.step_states.items():
            if sid not in executed_set and rec.state != StepLifecycleState.PENDING:
                raise ValueError(
                    f"unexecuted step '{sid}' must remain PENDING, found {rec.state.value}"
                )

        if self.lifecycle_state == WorkflowLifecycleState.COMPLETED:
            if self.terminal_outcome is None:
                raise ValueError("COMPLETED workflow must define terminal_outcome")
            if self.terminal_reason is None or not self.terminal_reason.strip():
                raise ValueError("COMPLETED workflow must define non-empty terminal_reason")

            for prior_sid in self.execution_order[:-1]:
                if self.step_states[prior_sid].state != StepLifecycleState.SUCCEEDED:
                    raise ValueError(
                        f"prior executed step '{prior_sid}' must be SUCCEEDED before advancing"
                    )

            if self.terminal_outcome == TaskTerminalOutcome.ANSWER:
                if self.total_steps_executed == 0:
                    raise ValueError("ANSWER outcome requires at least one executed step")
                if self.total_steps_executed != len(self.step_states):
                    raise ValueError("ANSWER outcome requires all workflow steps to execute")
                if any(
                    rec.state != StepLifecycleState.SUCCEEDED for rec in self.step_states.values()
                ):
                    raise ValueError("ANSWER outcome requires every step to reach SUCCEEDED")
            elif self.terminal_outcome == TaskTerminalOutcome.ABSTAIN:
                if self.total_steps_executed == 0:
                    raise ValueError("ABSTAIN outcome requires at least one executed step")
                last_rec = self.step_states[self.execution_order[-1]]
                if last_rec.state != StepLifecycleState.FAILED:
                    raise ValueError(
                        "ABSTAIN outcome requires the terminating step to halt as FAILED"
                    )
            elif (
                self.terminal_outcome in (TaskTerminalOutcome.REFUSE, TaskTerminalOutcome.FAILED)
                and self.total_steps_executed > 0
            ):
                last_rec = self.step_states[self.execution_order[-1]]
                if last_rec.state != StepLifecycleState.FAILED:
                    raise ValueError(
                        f"{self.terminal_outcome.value} outcome with executed steps "
                        "requires the terminating step to end as FAILED"
                    )
        elif self.terminal_outcome is not None:
            raise ValueError("non-COMPLETED workflow cannot set terminal_outcome")

        return self
