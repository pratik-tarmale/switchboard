"""Opt-in deterministic fault injection helpers for Stage 5B reliability testing."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from enum import StrEnum

from pydantic import Field, StrictInt, model_validator

from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ResidencyObservation,
    ResidencyStatus,
    StrictContractModel,
    TelemetrySource,
    TimingAndTokenTelemetry,
)
from switchboard.executors.base import InferenceExecutor
from switchboard.planner.contracts import StepLifecycleState
from switchboard.storage.sqlite import WorkflowCheckpoint


class FaultKind(StrEnum):
    """Supported opt-in Stage 5B fault injection classes (default NONE = inactive)."""

    NONE = "none"
    MALFORMED_JSON = "malformed_json"
    MODEL_UNAVAILABLE = "model_unavailable"
    TIMEOUT = "timeout"
    KILL_AFTER_COMMIT = "kill_after_commit"


class FaultSpec(StrictContractModel):
    """Explicit opt-in configuration targeting one deterministic workflow fault."""

    fault_kind: FaultKind = FaultKind.NONE
    target_step_id: str | None = Field(default=None, min_length=1, max_length=32)
    target_attempt_number: StrictInt = Field(default=1, ge=1, le=3)

    @model_validator(mode="after")
    def _validate_target(self) -> FaultSpec:
        if self.fault_kind != FaultKind.NONE and self.target_step_id is None:
            raise ValueError(
                f"target_step_id is required when fault_kind={self.fault_kind.value!r}"
            )
        return self


class FaultInjectingExecutor:
    """Executor decorator injecting deterministic model/transport faults when opted in."""

    def __init__(self, inner: InferenceExecutor, spec: FaultSpec) -> None:
        self._inner = inner
        self._spec = spec
        self._call_counts: dict[str, int] = {}
        self.injected_events: list[str] = []

    @property
    def spec(self) -> FaultSpec:
        return self._spec

    def observe_residency(self, model: ModelIdentity) -> ResidencyObservation:
        return self._inner.observe_residency(model)

    def execute(self, request: InferenceRequest) -> InferenceResult:
        attempt_idx = self._call_counts.get(request.step_id, 0) + 1
        self._call_counts[request.step_id] = attempt_idx

        matches = (
            self._spec.fault_kind
            in (FaultKind.MALFORMED_JSON, FaultKind.MODEL_UNAVAILABLE, FaultKind.TIMEOUT)
            and request.step_id == self._spec.target_step_id
            and attempt_idx == self._spec.target_attempt_number
        )
        if not matches:
            return self._inner.execute(request)

        kind = self._spec.fault_kind
        self.injected_events.append(f"{kind.value}:{request.step_id}:attempt={attempt_idx}")

        if kind == FaultKind.MALFORMED_JSON:
            base = self._inner.execute(request)
            return base.model_copy(
                update={
                    "status": ExecutionStatus.SUCCEEDED,
                    "output_text": 'NOT_JSON: ```json\n{"citations": ["incomplete"\n```',
                    "error": None,
                }
            )

        residency = self._safe_residency(request.model)
        if kind == FaultKind.MODEL_UNAVAILABLE:
            return InferenceResult(
                request_id=request.request_id,
                step_id=request.step_id,
                model_tag=request.model.tag,
                expected_digest=request.model.digest,
                observed_digest=None,
                status=ExecutionStatus.FAILED,
                output_text=None,
                done_reason=None,
                is_simulated=True,
                residency_before=residency,
                residency_after=residency,
                telemetry=TimingAndTokenTelemetry(source=TelemetrySource.UNAVAILABLE),
                error=ExecutionError(
                    kind=ExecutionErrorKind.MODEL_UNAVAILABLE,
                    message=(
                        f"Injected MODEL_UNAVAILABLE fault at step '{request.step_id}' "
                        f"(attempt {attempt_idx})."
                    ),
                    retryable=True,
                ),
            )

        return InferenceResult(
            request_id=request.request_id,
            step_id=request.step_id,
            model_tag=request.model.tag,
            expected_digest=request.model.digest,
            observed_digest=None,
            status=ExecutionStatus.FAILED,
            output_text=None,
            done_reason=None,
            is_simulated=True,
            residency_before=residency,
            residency_after=residency,
            telemetry=TimingAndTokenTelemetry(
                source=TelemetrySource.UNAVAILABLE,
                client_wall_ns=int(request.config.timeout_s * 1_000_000_000),
            ),
            error=ExecutionError(
                kind=ExecutionErrorKind.TIMEOUT,
                message=(
                    f"Injected TIMEOUT fault at step '{request.step_id}' (attempt {attempt_idx})."
                ),
                retryable=True,
            ),
        )

    def _safe_residency(self, model: ModelIdentity) -> ResidencyObservation:
        try:
            return self._inner.observe_residency(model)
        except Exception:
            return ResidencyObservation(
                status=ResidencyStatus.UNKNOWN,
                target_model_tag=model.tag,
            )

    def close(self) -> None:
        close_fn = getattr(self._inner, "close", None)
        if callable(close_fn):
            close_fn()


def build_checkpoint_fault_hook(
    spec: FaultSpec,
    *,
    exit_code: int = 137,
    emit_stderr_events: bool = False,
) -> Callable[[WorkflowCheckpoint], None] | None:
    """Build opt-in on_checkpoint_saved callback terminating the process after target commit."""
    if spec.fault_kind != FaultKind.KILL_AFTER_COMMIT and not emit_stderr_events:
        return None

    def _hook(ckpt: WorkflowCheckpoint) -> None:
        last_sid = ckpt.state.execution_order[-1] if ckpt.state.execution_order else None
        if emit_stderr_events and last_sid is not None:
            sys.stderr.write(
                f"[CHECKPOINT_COMMITTED] run_id={ckpt.state.run_id} step_id={last_sid} "
                f"state={ckpt.state.step_states[last_sid].state.value}\n"
            )
            sys.stderr.flush()

        if spec.fault_kind == FaultKind.KILL_AFTER_COMMIT and spec.target_step_id is not None:
            rec = ckpt.state.step_states.get(spec.target_step_id)
            if (
                rec is not None
                and rec.state != StepLifecycleState.PENDING
                and len(rec.attempts) >= spec.target_attempt_number
            ):
                sys.stdout.flush()
                sys.stderr.write(
                    f"[FAULT_INJECT] os._exit({exit_code}) after committed step "
                    f"'{spec.target_step_id}' "
                    f"(state={rec.state.value}, attempts={len(rec.attempts)})\n"
                )
                sys.stderr.flush()
                os._exit(exit_code)

    return _hook


__all__ = [
    "FaultInjectingExecutor",
    "FaultKind",
    "FaultSpec",
    "build_checkpoint_fault_hook",
]
