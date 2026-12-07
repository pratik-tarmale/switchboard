"""Validated Pydantic v2 contracts for Switchboard v3 inference execution.

Separates infrastructure-level execution outcomes (SUCCEEDED / FAILED) from
task-level semantic outcomes (ANSWER / ABSTAIN / REFUSE / FAILED), preserves
explicit integer-nanosecond timing units, keeps missing telemetry as ``None``,
distinguishes simulated from measured telemetry, and distinguishes unknown
residency from confirmed non-residency.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_KEEP_ALIVE_RE = re.compile(r"^(?:0|\d+|(?:\d+(?:\.\d+)?(?:ns|us|µs|ms|s|m|h))+)$")


class StrictContractModel(BaseModel):
    """Immutable, extra-forbidding base class rejecting NaN/Inf and extra fields."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class ModelTier(StrEnum):
    """Logical routing tier for local generation models."""

    SMALL = "small"
    LARGE = "large"


class RoutingStrategyId(StrEnum):
    """Supported routing strategy identifiers (Stages 3A-4C: A, B, C, D, E, and F)."""

    A = "A"
    B = "B"
    C = "C"
    D = "D"
    E = "E"
    F = "F"


class ResidencyRegime(StrEnum):
    """Experimental residency configuration on the primary GPU profile (P1)."""

    SINGLE_MODEL = "P1-A"
    SIMULTANEOUS = "P1-B"


class ResidencyStatus(StrEnum):
    """Observed residency state of a target model prior to or after an execution."""

    RESIDENT = "resident"
    NOT_RESIDENT = "not_resident"
    UNKNOWN = "unknown"


class TelemetrySource(StrEnum):
    """Provenance of timing and token telemetry."""

    MEASURED = "measured"
    SIMULATED = "simulated"
    UNAVAILABLE = "unavailable"


class ExecutionStatus(StrEnum):
    """Infrastructure outcome of a single inference call (not task correctness)."""

    SUCCEEDED = "succeeded"
    FAILED = "failed"


class TaskTerminalOutcome(StrEnum):
    """Task-level workflow terminal state (assigned by gateway/validators, never executors)."""

    ANSWER = "ANSWER"
    ABSTAIN = "ABSTAIN"
    REFUSE = "REFUSE"
    FAILED = "FAILED"


class ExecutionErrorKind(StrEnum):
    """Structured infrastructure error categories."""

    TIMEOUT = "timeout"
    MODEL_UNAVAILABLE = "model_unavailable"
    TRANSPORT_ERROR = "transport_error"
    MALFORMED_API_RESPONSE = "malformed_api_response"
    RESOURCE_GUARD_ABORT = "resource_guard_abort"


class ModelIdentity(StrictContractModel):
    """Pinned identity and metadata of a local quantized model."""

    tier: ModelTier
    tag: str = Field(min_length=1)
    digest: str
    quantization: str = Field(min_length=1)
    parameter_size: str = Field(min_length=1)
    max_context_length: StrictInt = Field(gt=0)
    disk_size_bytes: StrictInt | None = Field(default=None, ge=0)

    @field_validator("digest")
    @classmethod
    def _validate_digest(cls, value: str) -> str:
        normalized = value.removeprefix("sha256:").lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("digest must be a 64-character lowercase SHA-256 hex string")
        return normalized


class InferenceConfig(StrictContractModel):
    """Bounded per-request inference parameters."""

    num_ctx: StrictInt = Field(default=2048, ge=256, le=32768)
    num_predict: StrictInt = Field(default=160, ge=1, le=4096)
    temperature: StrictFloat = Field(default=0.0, ge=0.0, le=2.0)
    seed: StrictInt | None = Field(default=42, ge=0)
    keep_alive: str | StrictInt = Field(default="5m")
    timeout_s: StrictFloat = Field(default=120.0, gt=0.0, le=300.0)
    num_gpu: StrictInt | None = Field(default=None, ge=0)
    response_format: Literal["json"] | dict[str, Any] | None = Field(default=None)

    @field_validator("response_format")
    @classmethod
    def _validate_response_format(
        cls,
        value: Literal["json"] | dict[str, Any] | None,
    ) -> Literal["json"] | dict[str, Any] | None:
        if isinstance(value, dict):
            serialized = json.dumps(value, allow_nan=False, separators=(",", ":"))
            if len(serialized.encode("utf-8")) > 4096:
                raise ValueError("response_format JSON schema exceeds 4096 bytes")
        return value

    @field_validator("keep_alive", mode="before")
    @classmethod
    def _validate_keep_alive(cls, value: object) -> str | int:
        if isinstance(value, bool):
            raise ValueError("keep_alive cannot be a boolean")
        if isinstance(value, int):
            if value < 0:
                raise ValueError("numeric keep_alive must be non-negative (0 to unload)")
            return value
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped or not _KEEP_ALIVE_RE.match(stripped):
                raise ValueError(
                    "string keep_alive must be '0', integer seconds, or a non-negative duration "
                    "such as '5m' or '30s'"
                )
            return stripped
        raise ValueError("keep_alive must be a non-negative integer or duration string")


class ResidentModelInfo(StrictContractModel):
    """Snapshot entry describing one loaded model reported by runtime residency state."""

    name: str = Field(min_length=1)
    digest: str | None = None
    size_bytes: StrictInt = Field(ge=0)
    size_vram_bytes: StrictInt = Field(ge=0)
    context_length: StrictInt | None = Field(default=None, gt=0)
    gpu_offload_ratio: StrictFloat | None = Field(default=None, ge=0.0, le=1.0)
    expires_at: datetime | None = None
    runner: str | None = None

    @field_validator("digest")
    @classmethod
    def _validate_optional_digest(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.removeprefix("sha256:").lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("digest must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _validate_vram_bounds(self) -> ResidentModelInfo:
        if self.size_vram_bytes > self.size_bytes:
            raise ValueError("size_vram_bytes cannot exceed total resident size_bytes")
        return self


class ResidencyObservation(StrictContractModel):
    """Residency check around an inference request, separating unknown from absent."""

    target_model_tag: str = Field(min_length=1)
    status: ResidencyStatus
    observed_at_utc: datetime | None = None
    resident_models: tuple[ResidentModelInfo, ...] = ()

    @model_validator(mode="after")
    def _validate_status_consistency(self) -> ResidencyObservation:
        names = {m.name for m in self.resident_models}
        if self.status == ResidencyStatus.UNKNOWN and self.resident_models:
            raise ValueError("resident_models must be empty when residency status is UNKNOWN")
        if self.status == ResidencyStatus.RESIDENT and self.target_model_tag not in names:
            raise ValueError(
                "RESIDENT status requires target_model_tag to appear in resident_models"
            )
        if self.status == ResidencyStatus.NOT_RESIDENT and self.target_model_tag in names:
            raise ValueError(
                "NOT_RESIDENT status cannot include target_model_tag in resident_models"
            )
        return self

    @property
    def is_cold_start(self) -> bool | None:
        """Return True if confirmed cold, False if confirmed warm, None if unknown."""
        if self.status == ResidencyStatus.NOT_RESIDENT:
            return True
        if self.status == ResidencyStatus.RESIDENT:
            return False
        return None


class TimingAndTokenTelemetry(StrictContractModel):
    """Timing (integer nanoseconds) and token counts; missing metrics stay None."""

    source: TelemetrySource
    client_wall_ns: StrictInt | None = Field(default=None, ge=0)
    total_duration_ns: StrictInt | None = Field(default=None, ge=0)
    load_duration_ns: StrictInt | None = Field(default=None, ge=0)
    prompt_eval_duration_ns: StrictInt | None = Field(default=None, ge=0)
    eval_duration_ns: StrictInt | None = Field(default=None, ge=0)
    prompt_eval_count: StrictInt | None = Field(default=None, ge=0)
    eval_count: StrictInt | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_telemetry_invariants(self) -> TimingAndTokenTelemetry:
        server_fields = (
            self.total_duration_ns,
            self.load_duration_ns,
            self.prompt_eval_duration_ns,
            self.eval_duration_ns,
            self.prompt_eval_count,
            self.eval_count,
        )
        if self.source == TelemetrySource.UNAVAILABLE and any(v is not None for v in server_fields):
            raise ValueError("server telemetry fields must be None when source is UNAVAILABLE")

        if self.total_duration_ns is not None:
            for sub_name, sub_val in (
                ("load_duration_ns", self.load_duration_ns),
                ("prompt_eval_duration_ns", self.prompt_eval_duration_ns),
                ("eval_duration_ns", self.eval_duration_ns),
            ):
                if sub_val is not None and sub_val > self.total_duration_ns:
                    raise ValueError(f"{sub_name} ({sub_val}) cannot exceed total_duration_ns")

        if (
            self.eval_count is not None
            and self.eval_count > 0
            and self.eval_duration_ns is not None
            and self.eval_duration_ns == 0
        ):
            raise ValueError("eval_duration_ns cannot be 0 when eval_count > 0")

        if (
            self.prompt_eval_count is not None
            and self.prompt_eval_count > 0
            and self.prompt_eval_duration_ns is not None
            and self.prompt_eval_duration_ns == 0
        ):
            raise ValueError("prompt_eval_duration_ns cannot be 0 when prompt_eval_count > 0")

        return self

    @property
    def client_wall_ms(self) -> float | None:
        if self.client_wall_ns is None:
            return None
        return round(self.client_wall_ns / 1_000_000, 3)

    @property
    def load_duration_ms(self) -> float | None:
        if self.load_duration_ns is None:
            return None
        return round(self.load_duration_ns / 1_000_000, 3)

    @property
    def prefill_tok_per_s(self) -> float | None:
        if self.prompt_eval_count is None or not self.prompt_eval_duration_ns:
            return None
        return round(self.prompt_eval_count / (self.prompt_eval_duration_ns / 1_000_000_000), 2)

    @property
    def decode_tok_per_s(self) -> float | None:
        if self.eval_count is None or not self.eval_duration_ns:
            return None
        return round(self.eval_count / (self.eval_duration_ns / 1_000_000_000), 2)


class ExecutionError(StrictContractModel):
    """Structured failure record for executor-layer errors."""

    kind: ExecutionErrorKind
    message: str = Field(min_length=1)
    retryable: StrictBool
    http_status: StrictInt | None = Field(default=None, ge=100, le=599)
    raw_detail: str | None = None


class ExecutionOverheadNs(StrictContractModel):
    """Nanosecond breakdown separating total executor time from individual HTTP calls."""

    executor_total_wall_ns: StrictInt = Field(ge=0)
    tags_check_ns: StrictInt | None = Field(default=None, ge=0)
    residency_before_ns: StrictInt | None = Field(default=None, ge=0)
    resource_guard_ns: StrictInt | None = Field(default=None, ge=0)
    eviction_ns: StrictInt | None = Field(default=None, ge=0)
    eviction_verify_ns: StrictInt | None = Field(default=None, ge=0)
    inference_http_ns: StrictInt | None = Field(default=None, ge=0)
    residency_after_ns: StrictInt | None = Field(default=None, ge=0)
    evicted_model_tags: tuple[str, ...] = ()


class InferenceRequest(StrictContractModel):
    """Validated input contract passed to an executor."""

    request_id: str = Field(min_length=1)
    step_id: str = Field(min_length=1)
    model: ModelIdentity
    prompt: str = Field(min_length=1)
    config: InferenceConfig = Field(default_factory=InferenceConfig)
    system_prompt: str | None = None

    @model_validator(mode="after")
    def _validate_context_bound(self) -> InferenceRequest:
        if self.config.num_ctx > self.model.max_context_length:
            raise ValueError(
                f"config.num_ctx ({self.config.num_ctx}) exceeds "
                f"model.max_context_length ({self.model.max_context_length})"
            )
        return self


class InferenceResult(StrictContractModel):
    """Validated output contract returned by an executor.

    ``status == SUCCEEDED`` means the runtime returned a response payload without
    infrastructure error; it NEVER implies task-level correctness, schema
    validity, or groundedness (checked separately by downstream validators).
    """

    request_id: str = Field(min_length=1)
    step_id: str = Field(min_length=1)
    model_tag: str = Field(min_length=1)
    expected_digest: str
    observed_digest: str | None = None
    status: ExecutionStatus
    output_text: str | None = None
    done_reason: str | None = None
    is_simulated: StrictBool
    task_validated: StrictBool = Field(default=False)
    residency_before: ResidencyObservation
    residency_after: ResidencyObservation
    telemetry: TimingAndTokenTelemetry
    overhead: ExecutionOverheadNs | None = None
    error: ExecutionError | None = None

    @field_validator("expected_digest", "observed_digest")
    @classmethod
    def _validate_digests(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.removeprefix("sha256:").lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("digest must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _validate_result_consistency(self) -> InferenceResult:
        if self.task_validated:
            raise ValueError(
                "executors cannot mark task_validated=True; validators own task checks"
            )

        if self.status == ExecutionStatus.SUCCEEDED:
            if self.error is not None:
                raise ValueError("error must be None when status is SUCCEEDED")
            if self.output_text is None:
                raise ValueError("output_text cannot be None when status is SUCCEEDED")
            if self.observed_digest is not None and self.observed_digest != self.expected_digest:
                raise ValueError(
                    f"observed_digest ({self.observed_digest}) != expected_digest "
                    f"({self.expected_digest})"
                )
            for resident in self.residency_after.resident_models:
                if (
                    resident.name == self.model_tag
                    and resident.digest is not None
                    and resident.digest != self.expected_digest
                ):
                    raise ValueError(
                        f"resident model digest ({resident.digest}) != expected_digest "
                        f"({self.expected_digest})"
                    )
        else:
            if self.error is None:
                raise ValueError("error must be provided when status is FAILED")
            if self.output_text is not None:
                raise ValueError("output_text must be None when status is FAILED")

        if self.is_simulated and self.telemetry.source == TelemetrySource.MEASURED:
            raise ValueError("simulated result cannot report TelemetrySource.MEASURED")
        if not self.is_simulated and self.telemetry.source == TelemetrySource.SIMULATED:
            raise ValueError("non-simulated result cannot report TelemetrySource.SIMULATED")

        if self.residency_before.target_model_tag != self.model_tag:
            raise ValueError("residency_before.target_model_tag must match model_tag")
        if self.residency_after.target_model_tag != self.model_tag:
            raise ValueError("residency_after.target_model_tag must match model_tag")

        return self
