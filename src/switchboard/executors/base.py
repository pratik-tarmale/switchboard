"""Structural executor Protocol for Switchboard v3 inference backends."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from switchboard.contracts import (
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ResidencyObservation,
)


@runtime_checkable
class InferenceExecutor(Protocol):
    """Minimal structural interface for local or mocked inference executors."""

    def observe_residency(self, model: ModelIdentity) -> ResidencyObservation:
        """Inspect whether ``model`` is currently resident without modifying state."""
        ...

    def execute(self, request: InferenceRequest) -> InferenceResult:
        """Execute a single bounded inference request and return structured telemetry."""
        ...
