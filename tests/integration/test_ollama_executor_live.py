"""Opt-in live integration tests for OllamaExecutor (skipped unless --run-live)."""

from __future__ import annotations

import time

import pytest

from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    ModelIdentity,
    ResidencyStatus,
    TelemetrySource,
)
from switchboard.executors import OllamaExecutor
from switchboard.executors.ollama_transport import OllamaHttpTransport, OllamaTransportConfig

pytestmark = pytest.mark.live


def _live_req(
    *,
    step_id: str,
    model: ModelIdentity,
    num_ctx: int = 2048,
) -> InferenceRequest:
    return InferenceRequest(
        request_id="live-test",
        step_id=step_id,
        model=model,
        prompt="State two short rules for university exam attendance in plain text.",
        config=InferenceConfig(
            num_ctx=num_ctx,
            num_predict=64,
            temperature=0.0,
            seed=42,
            keep_alive="5m",
            timeout_s=60.0,
        ),
    )


def _cleanup_approved_only(transport: OllamaHttpTransport) -> None:
    approved = {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag}
    ps = transport.get_ps()
    if not ps.ok or ps.data is None:
        return
    unloaded_any = False
    for model in ps.data.models:
        if model.name in approved:
            transport.post_unload(model.name)
            unloaded_any = True
    if unloaded_any:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            ps_check = transport.get_ps()
            if (
                ps_check.ok
                and ps_check.data is not None
                and not any(m.name in approved for m in ps_check.data.models)
            ):
                break
            time.sleep(0.05)


def test_live_p1a_reuse_switching_p1b_coexistence_and_rejections() -> None:
    p1a_cfg = build_p1a_single_residency_config()
    p1b_cfg = build_p1b_simultaneous_residency_config()
    transport = OllamaHttpTransport(
        OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url, total_deadline_s=60.0),
        telemetry_source=TelemetrySource.MEASURED,
    )
    try:
        # Preflight: require healthy Ollama and zero active unrelated workloads
        assert transport.get_version().ok is True
        ps0 = transport.get_ps()
        assert ps0.ok and ps0.data is not None
        approved = {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag}
        unrelated_active = [m.name for m in ps0.data.models if m.name not in approved]
        assert unrelated_active == [], f"Unrelated active models present: {unrelated_active}"
        _cleanup_approved_only(transport)

        # 1. P1-A: Small -> Small warm reuse
        ex_p1a = OllamaExecutor(p1a_cfg, transport=transport)
        r1 = ex_p1a.execute(_live_req(step_id="p1a-s1", model=VERIFIED_SMALL_MODEL))
        assert r1.status == ExecutionStatus.SUCCEEDED
        assert r1.residency_before.status == ResidencyStatus.NOT_RESIDENT
        assert r1.residency_after.status == ResidencyStatus.RESIDENT
        assert r1.is_simulated is False
        assert r1.telemetry.source == TelemetrySource.MEASURED

        r2 = ex_p1a.execute(_live_req(step_id="p1a-s2", model=VERIFIED_SMALL_MODEL))
        assert r2.status == ExecutionStatus.SUCCEEDED
        assert r2.residency_before.status == ResidencyStatus.RESIDENT
        assert r2.overhead is not None and r2.overhead.eviction_ns is None

        # 2. P1-A: Small -> Large -> Small eviction and residency verification
        r3 = ex_p1a.execute(_live_req(step_id="p1a-l1", model=VERIFIED_LARGE_MODEL))
        assert r3.status == ExecutionStatus.SUCCEEDED
        assert r3.overhead is not None
        assert r3.overhead.evicted_model_tags == (VERIFIED_SMALL_MODEL.tag,)
        assert r3.residency_after.status == ResidencyStatus.RESIDENT
        assert [m.name for m in r3.residency_after.resident_models] == [VERIFIED_LARGE_MODEL.tag]

        r4 = ex_p1a.execute(_live_req(step_id="p1a-s3", model=VERIFIED_SMALL_MODEL))
        assert r4.status == ExecutionStatus.SUCCEEDED
        assert r4.overhead is not None
        assert r4.overhead.evicted_model_tags == (VERIFIED_LARGE_MODEL.tag,)
        assert [m.name for m in r4.residency_after.resident_models] == [VERIFIED_SMALL_MODEL.tag]

        _cleanup_approved_only(transport)

        # 3. P1-B: Small -> Large -> Small -> Large coexistence
        ex_p1b = OllamaExecutor(p1b_cfg, transport=transport)
        for step_id, model in (
            ("p1b-s1", VERIFIED_SMALL_MODEL),
            ("p1b-l1", VERIFIED_LARGE_MODEL),
            ("p1b-s2", VERIFIED_SMALL_MODEL),
            ("p1b-l2", VERIFIED_LARGE_MODEL),
        ):
            res = ex_p1b.execute(_live_req(step_id=step_id, model=model))
            assert res.status == ExecutionStatus.SUCCEEDED
            assert res.overhead is not None and res.overhead.eviction_ns is None
        ps_co = transport.get_ps()
        assert ps_co.ok and ps_co.data is not None
        assert {m.name for m in ps_co.data.models} == approved

        # 4. Reject incorrect digest and invalid context before generation
        bad_digest_model = VERIFIED_SMALL_MODEL.model_copy(update={"digest": "f" * 64})
        r_bad_dig = ex_p1a.execute(_live_req(step_id="neg-digest", model=bad_digest_model))
        assert r_bad_dig.status == ExecutionStatus.FAILED
        assert r_bad_dig.error is not None
        assert r_bad_dig.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert r_bad_dig.overhead is not None and r_bad_dig.overhead.inference_http_ns is None

        r_bad_ctx = ex_p1a.execute(
            _live_req(step_id="neg-ctx", model=VERIFIED_SMALL_MODEL, num_ctx=4096)
        )
        assert r_bad_ctx.status == ExecutionStatus.FAILED
        assert r_bad_ctx.error is not None
        assert r_bad_ctx.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert r_bad_ctx.overhead is not None and r_bad_ctx.overhead.inference_http_ns is None
    finally:
        _cleanup_approved_only(transport)
        transport.close()
