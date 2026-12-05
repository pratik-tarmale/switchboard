"""Deterministic, sleep-free, network-free mock executor for Stage 1A testing."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from switchboard.config import VERIFIED_LARGE_MODEL, VERIFIED_SMALL_MODEL
from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ResidencyObservation,
    ResidencyStatus,
    ResidentModelInfo,
    TelemetrySource,
    TimingAndTokenTelemetry,
)

_FIXED_TS = datetime(2026, 12, 4, 0, 0, 0, tzinfo=UTC)


class MockScenario(StrEnum):
    """Supported deterministic mock execution outcomes."""

    SUCCESS = "success"
    TIMEOUT = "timeout"
    MODEL_UNAVAILABLE = "model_unavailable"
    MALFORMED_MODEL_OUTPUT = "malformed_model_output"
    MALFORMED_API_RESPONSE = "malformed_api_response"
    MISSING_TELEMETRY = "missing_telemetry"


@dataclass(frozen=True)
class MockResponseSpec:
    """Scripted deterministic response definition for one mock call."""

    scenario: MockScenario = MockScenario.SUCCESS
    output_text: str = '{"answer": "ok"}'
    prompt_tokens: int = 128
    eval_tokens: int = 64
    cold_load_ns: int = 2_000_000_000
    warm_load_ns: int = 18_000_000
    prefill_ns: int = 40_000_000
    decode_ns: int = 500_000_000
    residency_unknown: bool = False
    observed_digest: str | None = None
    error_message: str | None = None
    http_status: int | None = None


def _default_catalog_digests() -> dict[str, str]:
    return {
        VERIFIED_SMALL_MODEL.tag: VERIFIED_SMALL_MODEL.digest,
        VERIFIED_LARGE_MODEL.tag: VERIFIED_LARGE_MODEL.digest,
    }


@dataclass
class MockExecutor:
    """Deterministic in-memory InferenceExecutor with zero sleeps or network I/O."""

    default_spec: MockResponseSpec = field(default_factory=MockResponseSpec)
    step_specs: dict[str, MockResponseSpec] = field(default_factory=dict)
    single_model_residency: bool = True
    catalog_digests: dict[str, str] = field(default_factory=_default_catalog_digests)
    _resident: dict[str, ResidentModelInfo] = field(default_factory=dict)
    call_history: list[InferenceRequest] = field(default_factory=list)
    eviction_history: list[tuple[str, ...]] = field(default_factory=list)

    def seed_resident(self, model: ModelIdentity, vram_bytes: int | None = None) -> None:
        """Pre-load a model in simulated residency state for warm-start tests."""
        size = model.disk_size_bytes or 1_000_000_000
        vram = size if vram_bytes is None else vram_bytes
        digest = self.catalog_digests.get(model.tag, model.digest)
        if self.single_model_residency:
            self._resident.clear()
        self._resident[model.tag] = ResidentModelInfo(
            name=model.tag,
            digest=digest,
            size_bytes=size,
            size_vram_bytes=vram,
            context_length=2048,
            gpu_offload_ratio=round(vram / size, 4) if size > 0 else None,
            runner="mock",
        )

    def observe_residency(self, model: ModelIdentity) -> ResidencyObservation:
        """Return simulated pre/post residency without sleeping or network I/O."""
        return self._build_observation(model.tag, unknown=False)

    def execute(self, request: InferenceRequest) -> InferenceResult:
        """Execute a deterministic mock scenario and return a validated InferenceResult."""
        self.call_history.append(request)
        spec = self.step_specs.get(request.step_id, self.default_spec)

        if spec.scenario == MockScenario.TIMEOUT:
            residency_before = self._build_observation(
                request.model.tag, unknown=spec.residency_unknown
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
                residency_before=residency_before,
                residency_after=self._build_observation(
                    request.model.tag, unknown=spec.residency_unknown
                ),
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.UNAVAILABLE,
                    client_wall_ns=int(request.config.timeout_s * 1_000_000_000),
                ),
                error=ExecutionError(
                    kind=ExecutionErrorKind.TIMEOUT,
                    message=spec.error_message
                    or f"Simulated request timed out after {request.config.timeout_s}s",
                    retryable=True,
                ),
            )

        if spec.scenario == MockScenario.MODEL_UNAVAILABLE:
            self._resident.pop(request.model.tag, None)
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
                residency_before=self._build_observation(request.model.tag, unknown=False),
                residency_after=self._build_observation(request.model.tag, unknown=False),
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.UNAVAILABLE,
                    client_wall_ns=5_000_000,
                ),
                error=ExecutionError(
                    kind=ExecutionErrorKind.MODEL_UNAVAILABLE,
                    message=spec.error_message
                    or f"Simulated model '{request.model.tag}' is not available",
                    retryable=False,
                    http_status=spec.http_status or 404,
                ),
            )

        if spec.scenario == MockScenario.MALFORMED_API_RESPONSE:
            residency_before = self._build_observation(
                request.model.tag, unknown=spec.residency_unknown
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
                residency_before=residency_before,
                residency_after=self._build_observation(
                    request.model.tag, unknown=spec.residency_unknown
                ),
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.UNAVAILABLE,
                    client_wall_ns=12_000_000,
                ),
                error=ExecutionError(
                    kind=ExecutionErrorKind.MALFORMED_API_RESPONSE,
                    message=spec.error_message or "Simulated HTTP/JSON telemetry payload invalid",
                    retryable=True,
                    http_status=spec.http_status or 200,
                    raw_detail="{corrupted_api_json:",
                ),
            )

        # Verify model identity independently from catalog/spec rather than echoing request.model.
        actual_digest = spec.observed_digest or self.catalog_digests.get(request.model.tag)
        if actual_digest is None or actual_digest != request.model.digest:
            residency_before = self._build_observation(
                request.model.tag, unknown=spec.residency_unknown
            )
            return InferenceResult(
                request_id=request.request_id,
                step_id=request.step_id,
                model_tag=request.model.tag,
                expected_digest=request.model.digest,
                observed_digest=actual_digest,
                status=ExecutionStatus.FAILED,
                output_text=None,
                done_reason=None,
                is_simulated=True,
                residency_before=residency_before,
                residency_after=self._build_observation(
                    request.model.tag, unknown=spec.residency_unknown
                ),
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.UNAVAILABLE,
                    client_wall_ns=5_000_000,
                ),
                error=ExecutionError(
                    kind=ExecutionErrorKind.MODEL_UNAVAILABLE,
                    message=(
                        f"Catalog digest mismatch for '{request.model.tag}': "
                        f"expected {request.model.digest}, found {actual_digest}"
                    ),
                    retryable=False,
                    http_status=404,
                ),
            )

        # In P1-A single-slot residency, explicitly evict any other model and verify its absence
        # before loading the target model. Consecutive same-model calls retain residency.
        if self.single_model_residency and not spec.residency_unknown:
            other_tags = tuple(tag for tag in self._resident if tag != request.model.tag)
            if other_tags:
                for tag in other_tags:
                    self._resident.pop(tag, None)
                self.eviction_history.append(other_tags)
                assert all(tag not in self._resident for tag in other_tags)

        residency_before = self._build_observation(
            request.model.tag, unknown=spec.residency_unknown
        )

        # Infrastructure succeeded (covers SUCCESS, MALFORMED_MODEL_OUTPUT, MISSING_TELEMETRY).
        self._update_residency_after_success(request, actual_digest)
        residency_after = self._build_observation(request.model.tag, unknown=spec.residency_unknown)

        output_text = (
            "{not valid model json:::"
            if spec.scenario == MockScenario.MALFORMED_MODEL_OUTPUT
            else spec.output_text
        )

        if spec.scenario == MockScenario.MISSING_TELEMETRY:
            telemetry = TimingAndTokenTelemetry(
                source=TelemetrySource.UNAVAILABLE,
                client_wall_ns=250_000_000,
            )
        else:
            was_resident = residency_before.status == ResidencyStatus.RESIDENT
            load_ns = spec.warm_load_ns if was_resident else spec.cold_load_ns
            total_ns = load_ns + spec.prefill_ns + spec.decode_ns + 5_000_000
            telemetry = TimingAndTokenTelemetry(
                source=TelemetrySource.SIMULATED,
                client_wall_ns=total_ns + 2_000_000,
                total_duration_ns=total_ns,
                load_duration_ns=load_ns,
                prompt_eval_duration_ns=spec.prefill_ns,
                eval_duration_ns=spec.decode_ns,
                prompt_eval_count=spec.prompt_tokens,
                eval_count=spec.eval_tokens,
            )

        return InferenceResult(
            request_id=request.request_id,
            step_id=request.step_id,
            model_tag=request.model.tag,
            expected_digest=request.model.digest,
            observed_digest=actual_digest,
            status=ExecutionStatus.SUCCEEDED,
            output_text=output_text,
            done_reason="stop",
            is_simulated=True,
            residency_before=residency_before,
            residency_after=residency_after,
            telemetry=telemetry,
            error=None,
        )

    def _build_observation(self, target_tag: str, *, unknown: bool) -> ResidencyObservation:
        if unknown:
            return ResidencyObservation(
                target_model_tag=target_tag,
                status=ResidencyStatus.UNKNOWN,
                observed_at_utc=None,
                resident_models=(),
            )
        models = tuple(self._resident.values())
        status = (
            ResidencyStatus.RESIDENT
            if target_tag in self._resident
            else ResidencyStatus.NOT_RESIDENT
        )
        return ResidencyObservation(
            target_model_tag=target_tag,
            status=status,
            observed_at_utc=_FIXED_TS,
            resident_models=models,
        )

    def _update_residency_after_success(
        self, request: InferenceRequest, actual_digest: str
    ) -> None:
        if request.config.keep_alive == 0 or request.config.keep_alive == "0":
            self._resident.pop(request.model.tag, None)
            return
        if self.single_model_residency:
            self._resident.clear()
        size = request.model.disk_size_bytes or 1_000_000_000
        self._resident[request.model.tag] = ResidentModelInfo(
            name=request.model.tag,
            digest=actual_digest,
            size_bytes=size,
            size_vram_bytes=size,
            context_length=request.config.num_ctx,
            gpu_offload_ratio=1.0,
            runner="mock",
        )
