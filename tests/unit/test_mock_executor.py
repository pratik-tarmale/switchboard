"""Unit tests for InferenceExecutor Protocol and deterministic MockExecutor."""

from __future__ import annotations

import json

from switchboard.config import VERIFIED_LARGE_MODEL, VERIFIED_SMALL_MODEL
from switchboard.contracts import (
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    ResidencyStatus,
    TelemetrySource,
)
from switchboard.executors import InferenceExecutor, MockExecutor, MockResponseSpec, MockScenario


def _make_request(
    *,
    step_id: str = "step-1",
    small: bool = True,
    keep_alive: str | int = "5m",
) -> InferenceRequest:
    model = VERIFIED_SMALL_MODEL if small else VERIFIED_LARGE_MODEL
    return InferenceRequest(
        request_id="req-001",
        step_id=step_id,
        model=model,
        prompt="Extract attendance threshold as JSON.",
        config=InferenceConfig(num_ctx=2048, num_predict=160, keep_alive=keep_alive),
    )


def test_mock_executor_satisfies_protocol_and_p1b_simultaneous_residency() -> None:
    executor = MockExecutor(single_model_residency=False)
    assert isinstance(executor, InferenceExecutor)

    # First call: cold load
    r1 = executor.execute(_make_request(step_id="s1", small=True))
    assert r1.status == ExecutionStatus.SUCCEEDED
    assert r1.is_simulated is True
    assert r1.task_validated is False
    assert r1.telemetry.source == TelemetrySource.SIMULATED
    assert r1.residency_before.status == ResidencyStatus.NOT_RESIDENT
    assert r1.residency_before.is_cold_start is True
    assert r1.residency_after.status == ResidencyStatus.RESIDENT
    assert r1.telemetry.load_duration_ns == executor.default_spec.cold_load_ns

    # Second call on same model: warm hit
    r2 = executor.execute(_make_request(step_id="s2", small=True))
    assert r2.residency_before.status == ResidencyStatus.RESIDENT
    assert r2.residency_before.is_cold_start is False
    assert r2.telemetry.load_duration_ns == executor.default_spec.warm_load_ns

    # Simultaneous regime (P1-B): loading large retains small in simulated residency
    r3 = executor.execute(_make_request(step_id="s3", small=False))
    assert r3.residency_after.status == ResidencyStatus.RESIDENT
    assert len(r3.residency_after.resident_models) == 2
    assert executor.eviction_history == []


def test_mock_executor_p1a_single_slot_reuse_and_explicit_eviction_on_switch() -> None:
    executor = MockExecutor(single_model_residency=True)

    # Cold load small with P1-A default keep_alive="5m"
    r1 = executor.execute(_make_request(step_id="s1", small=True, keep_alive="5m"))
    assert r1.residency_before.status == ResidencyStatus.NOT_RESIDENT
    assert r1.residency_after.status == ResidencyStatus.RESIDENT
    assert executor.eviction_history == []

    # Consecutive same-model request reuses residency (stays warm, no eviction)
    r2 = executor.execute(_make_request(step_id="s2", small=True, keep_alive="5m"))
    assert r2.residency_before.status == ResidencyStatus.RESIDENT
    assert r2.residency_before.is_cold_start is False
    assert r2.telemetry.load_duration_ns == executor.default_spec.warm_load_ns
    assert executor.eviction_history == []

    # Switching to large explicitly evicts small before loading large and verifies absence
    r3 = executor.execute(_make_request(step_id="s3", small=False, keep_alive="5m"))
    assert r3.residency_before.status == ResidencyStatus.NOT_RESIDENT
    assert r3.residency_before.resident_models == ()
    assert executor.eviction_history == [(VERIFIED_SMALL_MODEL.tag,)]
    assert executor.observe_residency(VERIFIED_SMALL_MODEL).status == ResidencyStatus.NOT_RESIDENT
    assert executor.observe_residency(VERIFIED_LARGE_MODEL).status == ResidencyStatus.RESIDENT

    # Consecutive large request also reuses residency
    r4 = executor.execute(_make_request(step_id="s4", small=False, keep_alive="5m"))
    assert r4.residency_before.status == ResidencyStatus.RESIDENT
    assert r4.residency_before.is_cold_start is False

    # Explicit keep_alive=0 override unloads after completion
    r5 = executor.execute(_make_request(step_id="s5", small=False, keep_alive=0))
    assert r5.residency_before.status == ResidencyStatus.RESIDENT
    assert r5.residency_after.status == ResidencyStatus.NOT_RESIDENT


def test_mock_executor_does_not_blindly_echo_request_digest() -> None:
    executor = MockExecutor()
    wrong_digest_model = VERIFIED_SMALL_MODEL.model_copy(update={"digest": "f" * 64})
    req = InferenceRequest(
        request_id="req-bad-digest",
        step_id="step-bad-digest",
        model=wrong_digest_model,
        prompt="hello",
    )
    res = executor.execute(req)
    assert res.status == ExecutionStatus.FAILED
    assert res.observed_digest == VERIFIED_SMALL_MODEL.digest
    assert res.error is not None
    assert res.error.kind == ExecutionErrorKind.MODEL_UNAVAILABLE


def test_mock_executor_timeout_and_model_unavailable() -> None:
    executor = MockExecutor(
        step_specs={
            "timeout-step": MockResponseSpec(scenario=MockScenario.TIMEOUT),
            "missing-model": MockResponseSpec(scenario=MockScenario.MODEL_UNAVAILABLE),
        }
    )

    res_to = executor.execute(_make_request(step_id="timeout-step"))
    assert res_to.status == ExecutionStatus.FAILED
    assert res_to.output_text is None
    assert res_to.error is not None
    assert res_to.error.kind == ExecutionErrorKind.TIMEOUT
    assert res_to.error.retryable is True
    assert res_to.telemetry.source == TelemetrySource.UNAVAILABLE
    assert res_to.telemetry.total_duration_ns is None

    res_unavail = executor.execute(_make_request(step_id="missing-model"))
    assert res_unavail.status == ExecutionStatus.FAILED
    assert res_unavail.error is not None
    assert res_unavail.error.kind == ExecutionErrorKind.MODEL_UNAVAILABLE
    assert res_unavail.error.retryable is False
    assert res_unavail.error.http_status == 404


def test_mock_executor_distinguishes_malformed_output_from_malformed_api() -> None:
    executor = MockExecutor(
        step_specs={
            "bad-content": MockResponseSpec(scenario=MockScenario.MALFORMED_MODEL_OUTPUT),
            "bad-http": MockResponseSpec(scenario=MockScenario.MALFORMED_API_RESPONSE),
        }
    )

    # Malformed generated text: infrastructure SUCCEEDED, validator must inspect output_text
    res_content = executor.execute(_make_request(step_id="bad-content"))
    assert res_content.status == ExecutionStatus.SUCCEEDED
    assert res_content.error is None
    assert res_content.task_validated is False
    assert res_content.output_text is not None
    try:
        json.loads(res_content.output_text)
        raised = False
    except json.JSONDecodeError:
        raised = True
    assert raised is True

    # Malformed HTTP/telemetry payload: infrastructure FAILED
    res_api = executor.execute(_make_request(step_id="bad-http"))
    assert res_api.status == ExecutionStatus.FAILED
    assert res_api.output_text is None
    assert res_api.error is not None
    assert res_api.error.kind == ExecutionErrorKind.MALFORMED_API_RESPONSE
    assert res_api.telemetry.source == TelemetrySource.UNAVAILABLE


def test_mock_executor_missing_telemetry_and_unknown_residency() -> None:
    executor = MockExecutor(
        default_spec=MockResponseSpec(
            scenario=MockScenario.MISSING_TELEMETRY,
            residency_unknown=True,
        )
    )
    res = executor.execute(_make_request(step_id="no-tel"))
    assert res.status == ExecutionStatus.SUCCEEDED
    assert res.is_simulated is True
    assert res.residency_before.status == ResidencyStatus.UNKNOWN
    assert res.residency_before.is_cold_start is None
    assert res.telemetry.source == TelemetrySource.UNAVAILABLE
    assert res.telemetry.total_duration_ns is None
    assert res.telemetry.eval_count is None
    assert res.telemetry.decode_tok_per_s is None
