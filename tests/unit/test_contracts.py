"""Unit tests for Switchboard v3 typed contracts and configuration."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from switchboard.config import (
    HARDWARE_VALIDATED_MAX_CTX,
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    SwitchboardConfig,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ModelTier,
    ResidencyObservation,
    ResidencyRegime,
    ResidencyStatus,
    ResidentModelInfo,
    TaskTerminalOutcome,
    TelemetrySource,
    TimingAndTokenTelemetry,
)


def test_verified_stage01_config_profiles() -> None:
    p1a = build_p1a_single_residency_config()
    p1b = build_p1b_simultaneous_residency_config()

    # P1-A is single-slot residency (reuses same model via keep_alive="5m", evicts on switch)
    assert p1a.residency_regime == ResidencyRegime.SINGLE_MODEL
    assert p1a.max_resident_models == 1
    assert p1a.evict_other_models_before_load is True
    assert p1a.default_inference.keep_alive == "5m"
    assert p1a.hardware_validated_max_ctx == HARDWARE_VALIDATED_MAX_CTX == 2048

    # P1-B allows simultaneous residency of both models
    assert p1b.residency_regime == ResidencyRegime.SIMULTANEOUS
    assert p1b.max_resident_models == 2
    assert p1b.evict_other_models_before_load is False
    assert p1b.default_inference.keep_alive == "5m"

    assert p1a.model_for_tier(ModelTier.SMALL) == VERIFIED_SMALL_MODEL
    assert p1a.model_for_tier(ModelTier.LARGE) == VERIFIED_LARGE_MODEL
    assert VERIFIED_SMALL_MODEL.digest.startswith("65ec06548149")
    assert VERIFIED_LARGE_MODEL.digest.startswith("845dbda0ea48")


def test_config_rejects_invalid_regime_combinations_and_ctx_overflow() -> None:
    with pytest.raises(ValidationError):
        SwitchboardConfig(small_model=VERIFIED_LARGE_MODEL, large_model=VERIFIED_LARGE_MODEL)

    same_digest_large = ModelIdentity(
        tier=ModelTier.LARGE,
        tag="custom:7b",
        digest=VERIFIED_SMALL_MODEL.digest,
        quantization="Q4_K_M",
        parameter_size="7B",
        max_context_length=32768,
    )
    with pytest.raises(ValidationError):
        SwitchboardConfig(small_model=VERIFIED_SMALL_MODEL, large_model=same_digest_large)

    # P1-A cannot allow multiple resident models or disable eviction
    with pytest.raises(ValidationError):
        SwitchboardConfig(
            residency_regime=ResidencyRegime.SINGLE_MODEL,
            max_resident_models=2,
            evict_other_models_before_load=True,
        )
    with pytest.raises(ValidationError):
        SwitchboardConfig(
            residency_regime=ResidencyRegime.SINGLE_MODEL,
            max_resident_models=1,
            evict_other_models_before_load=False,
        )

    # Hardware-validated context enforcement on profile requests
    p1a = build_p1a_single_residency_config()
    over_hw_req = InferenceRequest(
        request_id="req-hw",
        step_id="step-hw",
        model=VERIFIED_SMALL_MODEL,
        prompt="hello",
        config=InferenceConfig(num_ctx=4096),
    )
    with pytest.raises(ValueError, match="hardware-validated"):
        p1a.validate_request_for_profile(over_hw_req)

    # Mismatched pinned digest rejected by profile validation
    wrong_digest_model = VERIFIED_SMALL_MODEL.model_copy(update={"digest": "f" * 64})
    wrong_req = InferenceRequest(
        request_id="req-digest",
        step_id="step-digest",
        model=wrong_digest_model,
        prompt="hello",
        config=InferenceConfig(num_ctx=2048),
    )
    with pytest.raises(ValueError, match="does not match"):
        p1a.validate_request_for_profile(wrong_req)


@pytest.mark.parametrize("bad_digest", ["abc123", "z" * 64, ""])
def test_model_identity_rejects_invalid_digest(bad_digest: str) -> None:
    with pytest.raises(ValidationError):
        ModelIdentity(
            tier=ModelTier.SMALL,
            tag="qwen2.5:1.5b-instruct-q4_K_M",
            digest=bad_digest,
            quantization="Q4_K_M",
            parameter_size="1.5B",
            max_context_length=32768,
        )


def test_inference_config_bounds_strict_types_and_keep_alive() -> None:
    cfg = InferenceConfig(num_ctx=256, num_predict=1, temperature=0.0, keep_alive=0, timeout_s=0.5)
    assert cfg.keep_alive == 0

    cfg_str = InferenceConfig(keep_alive="30s")
    assert cfg_str.keep_alive == "30s"

    for kwargs in (
        {"num_ctx": 128},
        {"num_ctx": 65536},
        {"num_ctx": True},
        {"num_ctx": "2048"},
        {"num_predict": 0},
        {"num_predict": 5000},
        {"num_predict": False},
        {"temperature": math.nan},
        {"temperature": "0.5"},
        {"temperature": True},
        {"timeout_s": math.inf},
        {"timeout_s": -math.inf},
        {"timeout_s": 0.0},
        {"timeout_s": 301.0},
        {"keep_alive": -1},
        {"keep_alive": ""},
        {"keep_alive": "forever"},
        {"keep_alive": "-5m"},
        {"keep_alive": 1.5},
        {"keep_alive": True},
    ):
        with pytest.raises(ValidationError):
            InferenceConfig(**kwargs)


def test_strict_no_coercion_across_contracts() -> None:
    with pytest.raises(ValidationError):
        ExecutionError(
            kind=ExecutionErrorKind.TIMEOUT,
            message="timeout",
            retryable="true",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        ExecutionError(
            kind=ExecutionErrorKind.TIMEOUT,
            message="timeout",
            retryable=1,  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        TimingAndTokenTelemetry(
            source=TelemetrySource.MEASURED,
            eval_count=True,  # type: ignore[arg-type]
            eval_duration_ns=1_000_000,
        )

    with pytest.raises(ValidationError):
        TimingAndTokenTelemetry(
            source=TelemetrySource.MEASURED,
            eval_count="10",  # type: ignore[arg-type]
            eval_duration_ns=1_000_000,
        )

    with pytest.raises(ValidationError):
        ResidentModelInfo(
            name=VERIFIED_SMALL_MODEL.tag,
            size_bytes=100,
            size_vram_bytes=100,
            gpu_offload_ratio=math.nan,
        )


def test_inference_request_rejects_ctx_above_model_limit() -> None:
    small_ctx_model = ModelIdentity(
        tier=ModelTier.SMALL,
        tag="tiny:1b",
        digest="a" * 64,
        quantization="Q4_K_M",
        parameter_size="1B",
        max_context_length=1024,
    )
    with pytest.raises(ValidationError):
        InferenceRequest(
            request_id="req-1",
            step_id="step-1",
            model=small_ctx_model,
            prompt="hello",
            config=InferenceConfig(num_ctx=2048),
        )


def test_residency_distinguishes_unknown_from_not_resident() -> None:
    unknown = ResidencyObservation(
        target_model_tag=VERIFIED_SMALL_MODEL.tag,
        status=ResidencyStatus.UNKNOWN,
    )
    not_resident = ResidencyObservation(
        target_model_tag=VERIFIED_SMALL_MODEL.tag,
        status=ResidencyStatus.NOT_RESIDENT,
    )
    resident = ResidencyObservation(
        target_model_tag=VERIFIED_SMALL_MODEL.tag,
        status=ResidencyStatus.RESIDENT,
        resident_models=(
            ResidentModelInfo(
                name=VERIFIED_SMALL_MODEL.tag,
                digest=VERIFIED_SMALL_MODEL.digest,
                size_bytes=1_108_565_032,
                size_vram_bytes=1_108_565_032,
                context_length=2048,
                gpu_offload_ratio=1.0,
            ),
        ),
    )

    assert unknown.is_cold_start is None
    assert not_resident.is_cold_start is True
    assert resident.is_cold_start is False

    # UNKNOWN cannot carry a resident_models list
    with pytest.raises(ValidationError):
        ResidencyObservation(
            target_model_tag=VERIFIED_SMALL_MODEL.tag,
            status=ResidencyStatus.UNKNOWN,
            resident_models=resident.resident_models,
        )

    # RESIDENT must include target_model_tag
    with pytest.raises(ValidationError):
        ResidencyObservation(
            target_model_tag=VERIFIED_LARGE_MODEL.tag,
            status=ResidencyStatus.RESIDENT,
            resident_models=resident.resident_models,
        )

    # VRAM cannot exceed total resident size
    with pytest.raises(ValidationError):
        ResidentModelInfo(
            name=VERIFIED_SMALL_MODEL.tag,
            size_bytes=100,
            size_vram_bytes=200,
        )


def test_telemetry_preserves_missing_as_none_and_enforces_invariants() -> None:
    unavailable = TimingAndTokenTelemetry(
        source=TelemetrySource.UNAVAILABLE,
        client_wall_ns=15_000_000,
    )
    assert unavailable.total_duration_ns is None
    assert unavailable.load_duration_ms is None
    assert unavailable.prefill_tok_per_s is None
    assert unavailable.decode_tok_per_s is None

    # UNAVAILABLE must not carry server durations
    with pytest.raises(ValidationError):
        TimingAndTokenTelemetry(
            source=TelemetrySource.UNAVAILABLE,
            total_duration_ns=1_000_000,
        )

    # Sub-duration cannot exceed total_duration_ns
    with pytest.raises(ValidationError):
        TimingAndTokenTelemetry(
            source=TelemetrySource.MEASURED,
            total_duration_ns=1_000_000,
            load_duration_ns=2_000_000,
        )

    # Positive tokens with zero duration rejected
    with pytest.raises(ValidationError):
        TimingAndTokenTelemetry(
            source=TelemetrySource.MEASURED,
            eval_count=10,
            eval_duration_ns=0,
        )


def test_inference_result_consistency_and_task_separation() -> None:
    obs = ResidencyObservation(
        target_model_tag=VERIFIED_SMALL_MODEL.tag,
        status=ResidencyStatus.NOT_RESIDENT,
    )
    sim_tel = TimingAndTokenTelemetry(
        source=TelemetrySource.SIMULATED,
        client_wall_ns=100_000_000,
        total_duration_ns=95_000_000,
        load_duration_ns=50_000_000,
        prompt_eval_duration_ns=10_000_000,
        eval_duration_ns=30_000_000,
        prompt_eval_count=20,
        eval_count=6,
    )

    # SUCCEEDED cannot carry an error or claim task_validated=True
    with pytest.raises(ValidationError):
        InferenceResult(
            request_id="r1",
            step_id="s1",
            model_tag=VERIFIED_SMALL_MODEL.tag,
            expected_digest=VERIFIED_SMALL_MODEL.digest,
            status=ExecutionStatus.SUCCEEDED,
            output_text="ok",
            is_simulated=True,
            residency_before=obs,
            residency_after=obs,
            telemetry=sim_tel,
            error=ExecutionError(kind=ExecutionErrorKind.TIMEOUT, message="boom", retryable=True),
        )

    with pytest.raises(ValidationError):
        InferenceResult(
            request_id="r1",
            step_id="s1",
            model_tag=VERIFIED_SMALL_MODEL.tag,
            expected_digest=VERIFIED_SMALL_MODEL.digest,
            status=ExecutionStatus.SUCCEEDED,
            output_text="ok",
            is_simulated=True,
            task_validated=True,
            residency_before=obs,
            residency_after=obs,
            telemetry=sim_tel,
        )

    # Simulated flag must agree with TelemetrySource
    with pytest.raises(ValidationError):
        InferenceResult(
            request_id="r1",
            step_id="s1",
            model_tag=VERIFIED_SMALL_MODEL.tag,
            expected_digest=VERIFIED_SMALL_MODEL.digest,
            status=ExecutionStatus.SUCCEEDED,
            output_text="ok",
            is_simulated=True,
            residency_before=obs,
            residency_after=obs,
            telemetry=sim_tel.model_copy(update={"source": TelemetrySource.MEASURED}),
        )

    # Digest mismatch rejected (both observed_digest and resident_after digest)
    with pytest.raises(ValidationError):
        InferenceResult(
            request_id="r1",
            step_id="s1",
            model_tag=VERIFIED_SMALL_MODEL.tag,
            expected_digest=VERIFIED_SMALL_MODEL.digest,
            observed_digest="b" * 64,
            status=ExecutionStatus.SUCCEEDED,
            output_text="ok",
            is_simulated=True,
            residency_before=obs,
            residency_after=obs,
            telemetry=sim_tel,
        )

    mismatched_res_after = ResidencyObservation(
        target_model_tag=VERIFIED_SMALL_MODEL.tag,
        status=ResidencyStatus.RESIDENT,
        resident_models=(
            ResidentModelInfo(
                name=VERIFIED_SMALL_MODEL.tag,
                digest="c" * 64,
                size_bytes=1_000_000,
                size_vram_bytes=1_000_000,
            ),
        ),
    )
    with pytest.raises(ValidationError):
        InferenceResult(
            request_id="r1",
            step_id="s1",
            model_tag=VERIFIED_SMALL_MODEL.tag,
            expected_digest=VERIFIED_SMALL_MODEL.digest,
            observed_digest=None,
            status=ExecutionStatus.SUCCEEDED,
            output_text="ok",
            is_simulated=True,
            residency_before=obs,
            residency_after=mismatched_res_after,
            telemetry=sim_tel,
        )

    # TaskTerminalOutcome stays strictly distinct from ExecutionStatus
    assert set(TaskTerminalOutcome) == {"ANSWER", "ABSTAIN", "REFUSE", "FAILED"}
    assert set(ExecutionStatus) == {"succeeded", "failed"}
