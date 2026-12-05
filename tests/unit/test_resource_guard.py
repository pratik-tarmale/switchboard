"""Deterministic offline tests for ResourceGuard and OllamaExecutor integration."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx
import pytest
from pydantic import ValidationError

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
    ResidencyObservation,
    ResidencyRegime,
    ResidencyStatus,
    ResidentModelInfo,
    TelemetrySource,
)
from switchboard.executors import OllamaExecutor
from switchboard.executors.ollama_transport import OllamaHttpTransport, OllamaTransportConfig
from switchboard.resource_guard import (
    MIB,
    GpuVramSnapshot,
    HostRamSnapshot,
    ResourceDecisionReason,
    ResourceGuard,
    ResourcePolicy,
    ResourceTransitionKind,
)


@dataclass
class FakeRamProvider:
    snapshots: list[HostRamSnapshot | Exception] = field(default_factory=list)

    def read_ram(self) -> HostRamSnapshot:
        item = self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]
        if isinstance(item, Exception):
            raise item
        return item


@dataclass
class FakeVramProvider:
    snapshots: list[GpuVramSnapshot | Exception] = field(default_factory=list)

    def read_vram(self) -> GpuVramSnapshot:
        item = self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]
        if isinstance(item, Exception):
            raise item
        return item


def _req(model: ModelIdentity = VERIFIED_SMALL_MODEL) -> InferenceRequest:
    return InferenceRequest(
        request_id="rg-req",
        step_id="rg-step",
        model=model,
        prompt="Check attendance rule.",
        config=InferenceConfig(num_ctx=2048, num_predict=64, keep_alive="5m"),
    )


def _resident(model: ModelIdentity) -> ResidentModelInfo:
    size = model.disk_size_bytes or 1_000_000_000
    return ResidentModelInfo(
        name=model.tag,
        digest=model.digest,
        size_bytes=size,
        size_vram_bytes=size,
        context_length=2048,
        gpu_offload_ratio=1.0,
    )


def test_snapshot_bounds_and_cold_load_boundary_thresholds() -> None:
    with pytest.raises(ValidationError):
        HostRamSnapshot(avail_bytes=200, total_bytes=100)
    with pytest.raises(ValidationError):
        GpuVramSnapshot(free_mib=9000, total_mib=8188)

    policy = ResourcePolicy()
    assert policy.small_required_free_vram_mib == 1450
    assert policy.large_required_free_vram_mib == 4850
    assert policy.small_required_avail_ram_bytes == 1280 * MIB
    assert policy.large_required_avail_ram_bytes == 1536 * MIB
    assert policy.min_warm_free_vram_mib == 256
    assert policy.min_warm_avail_ram_bytes == 1024 * MIB

    obs_cold_large = ResidencyObservation(
        target_model_tag=VERIFIED_LARGE_MODEL.tag,
        status=ResidencyStatus.NOT_RESIDENT,
    )

    # Exact threshold boundary passes
    guard_ok = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=1536 * MIB)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=4850, total_mib=8188)]),
        policy=policy,
    )
    dec_ok = guard_ok.check_before_inference(
        _req(VERIFIED_LARGE_MODEL), obs_cold_large, regime=ResidencyRegime.SINGLE_MODEL
    )
    assert dec_ok.allowed is True
    assert dec_ok.transition == ResourceTransitionKind.COLD_LOAD
    assert dec_ok.reason == ResourceDecisionReason.ALLOWED

    # 1 byte below RAM threshold fails
    guard_low_ram = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=1536 * MIB - 1)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=7000, total_mib=8188)]),
        policy=policy,
    )
    dec_low_ram = guard_low_ram.check_before_inference(
        _req(VERIFIED_LARGE_MODEL), obs_cold_large, regime=ResidencyRegime.SINGLE_MODEL
    )
    assert dec_low_ram.allowed is False
    assert dec_low_ram.reason == ResourceDecisionReason.INSUFFICIENT_HOST_RAM

    # 1 MiB below VRAM threshold fails (and 0 MiB is distinct from None)
    guard_low_vram = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=3000 * MIB)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=4849, total_mib=8188)]),
        policy=policy,
    )
    dec_low_vram = guard_low_vram.check_before_inference(
        _req(VERIFIED_LARGE_MODEL), obs_cold_large, regime=ResidencyRegime.SINGLE_MODEL
    )
    assert dec_low_vram.allowed is False
    assert dec_low_vram.reason == ResourceDecisionReason.INSUFFICIENT_GPU_VRAM
    assert dec_low_vram.free_vram_mib == 4849


def test_missing_observations_provider_failures_and_unknown_residency() -> None:
    obs_cold = ResidencyObservation(
        target_model_tag=VERIFIED_SMALL_MODEL.tag,
        status=ResidencyStatus.NOT_RESIDENT,
    )

    # Missing RAM -> HOST_RAM_UNAVAILABLE (not coerced to 0)
    g_no_ram = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=None, error="probe failed")]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=7000, total_mib=8188)]),
    )
    d_no_ram = g_no_ram.check_before_inference(
        _req(), obs_cold, regime=ResidencyRegime.SINGLE_MODEL
    )
    assert d_no_ram.allowed is False
    assert d_no_ram.reason == ResourceDecisionReason.HOST_RAM_UNAVAILABLE
    assert d_no_ram.avail_ram_bytes is None

    # Provider exception caught safely -> GPU_VRAM_UNAVAILABLE
    g_exc_vram = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=3000 * MIB)]),
        vram_provider=FakeVramProvider([RuntimeError("nvidia-smi crashed")]),
    )
    d_exc_vram = g_exc_vram.check_before_inference(
        _req(), obs_cold, regime=ResidencyRegime.SINGLE_MODEL
    )
    assert d_exc_vram.allowed is False
    assert d_exc_vram.reason == ResourceDecisionReason.GPU_VRAM_UNAVAILABLE
    assert d_exc_vram.free_vram_mib is None

    # Unknown residency fails safely
    obs_unknown = ResidencyObservation(
        target_model_tag=VERIFIED_SMALL_MODEL.tag,
        status=ResidencyStatus.UNKNOWN,
    )
    g_ok = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=3000 * MIB)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=7000, total_mib=8188)]),
    )
    d_unk = g_ok.check_before_inference(_req(), obs_unknown, regime=ResidencyRegime.SINGLE_MODEL)
    assert d_unk.allowed is False
    assert d_unk.reason == ResourceDecisionReason.RESIDENCY_UNKNOWN


def test_warm_reuse_and_coexistence_do_not_double_count_resident_models() -> None:
    # 7B is already resident, so free_vram_mib=2300 (< 4850 cold requirement).
    # Warm reuse must NOT double-count 7B's occupied VRAM!
    obs_warm_large = ResidencyObservation(
        target_model_tag=VERIFIED_LARGE_MODEL.tag,
        status=ResidencyStatus.RESIDENT,
        resident_models=(_resident(VERIFIED_LARGE_MODEL),),
    )
    guard_warm = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=2048 * MIB)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=2300, total_mib=8188)]),
    )
    d_warm = guard_warm.check_before_inference(
        _req(VERIFIED_LARGE_MODEL),
        obs_warm_large,
        regime=ResidencyRegime.SINGLE_MODEL,
        other_approved_tag=VERIFIED_SMALL_MODEL.tag,
    )
    assert d_warm.allowed is True
    assert d_warm.transition == ResourceTransitionKind.WARM_REUSE
    assert d_warm.snapshot.host_ram.probe_wall_ns is not None
    assert d_warm.snapshot.gpu_vram.probe_wall_ns is not None

    # Warm reuse still enforces tightened warm safety floor (256 MiB VRAM / 1024 MiB RAM)
    guard_starved_warm = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=1024 * MIB - 1)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=2300, total_mib=8188)]),
    )
    d_starved = guard_starved_warm.check_before_inference(
        _req(VERIFIED_LARGE_MODEL),
        obs_warm_large,
        regime=ResidencyRegime.SINGLE_MODEL,
    )
    assert d_starved.allowed is False
    assert d_starved.reason == ResourceDecisionReason.INSUFFICIENT_HOST_RAM

    guard_low_warm_vram = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=2048 * MIB)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=255, total_mib=8188)]),
    )
    d_low_warm_vram = guard_low_warm_vram.check_before_inference(
        _req(VERIFIED_LARGE_MODEL),
        obs_warm_large,
        regime=ResidencyRegime.SINGLE_MODEL,
    )
    assert d_low_warm_vram.allowed is False
    assert d_low_warm_vram.reason == ResourceDecisionReason.INSUFFICIENT_GPU_VRAM

    # P1-B coexistence: Small is already resident (free_vram_mib=6600 already deducts Small).
    # Coexistence check only requires 4850 MiB for Large, NOT Small + Large!
    obs_coexist = ResidencyObservation(
        target_model_tag=VERIFIED_LARGE_MODEL.tag,
        status=ResidencyStatus.NOT_RESIDENT,
        resident_models=(_resident(VERIFIED_SMALL_MODEL),),
    )
    guard_co = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=2500 * MIB)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=6600, total_mib=8188)]),
    )
    d_co = guard_co.check_before_inference(
        _req(VERIFIED_LARGE_MODEL),
        obs_coexist,
        regime=ResidencyRegime.SIMULTANEOUS,
        other_approved_tag=VERIFIED_SMALL_MODEL.tag,
    )
    assert d_co.allowed is True
    assert d_co.transition == ResourceTransitionKind.COEXISTENCE_LOAD
    assert d_co.required_vram_mib == 4850


def test_p1a_switching_pre_eviction_and_post_eviction_checks() -> None:
    obs_small_resident = ResidencyObservation(
        target_model_tag=VERIFIED_LARGE_MODEL.tag,
        status=ResidencyStatus.NOT_RESIDENT,
        resident_models=(_resident(VERIFIED_SMALL_MODEL),),
    )
    # Before eviction, free_vram=3500 (< 4850) is allowed for PRE_EVICTION_CHECK
    guard = ResourceGuard(
        ram_provider=FakeRamProvider(
            [
                HostRamSnapshot(avail_bytes=2500 * MIB),
                HostRamSnapshot(avail_bytes=3000 * MIB),
            ]
        ),
        vram_provider=FakeVramProvider(
            [
                GpuVramSnapshot(free_mib=3500, total_mib=8188),
                GpuVramSnapshot(free_mib=7500, total_mib=8188),
            ]
        ),
    )
    d_pre = guard.check_before_inference(
        _req(VERIFIED_LARGE_MODEL),
        obs_small_resident,
        regime=ResidencyRegime.SINGLE_MODEL,
        other_approved_tag=VERIFIED_SMALL_MODEL.tag,
    )
    assert d_pre.allowed is True
    assert d_pre.transition == ResourceTransitionKind.PRE_EVICTION_CHECK

    obs_post_clean = ResidencyObservation(
        target_model_tag=VERIFIED_LARGE_MODEL.tag,
        status=ResidencyStatus.NOT_RESIDENT,
        resident_models=(),
    )
    d_post = guard.check_post_eviction(
        _req(VERIFIED_LARGE_MODEL),
        obs_post_clean,
        evicted_model_tag=VERIFIED_SMALL_MODEL.tag,
    )
    assert d_post.allowed is True
    assert d_post.transition == ResourceTransitionKind.POST_EVICTION_LOAD

    # Conflict if evicted model still present
    d_conflict = guard.check_post_eviction(
        _req(VERIFIED_LARGE_MODEL),
        obs_small_resident,
        evicted_model_tag=VERIFIED_SMALL_MODEL.tag,
    )
    assert d_conflict.allowed is False
    assert d_conflict.reason == ResourceDecisionReason.RESIDENCY_CONFLICT


def test_ollama_executor_integrates_resource_guard_before_and_after_eviction() -> None:
    resident: dict[str, dict[str, object]] = {
        VERIFIED_SMALL_MODEL.tag: {
            "name": VERIFIED_SMALL_MODEL.tag,
            "model": VERIFIED_SMALL_MODEL.tag,
            "size": 1_000_000_000,
            "size_vram": 1_000_000_000,
            "digest": VERIFIED_SMALL_MODEL.digest,
        }
    }
    gen_calls: list[str] = []
    unload_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": VERIFIED_SMALL_MODEL.tag,
                            "size": 986_061_892,
                            "digest": VERIFIED_SMALL_MODEL.digest,
                        },
                        {
                            "name": VERIFIED_LARGE_MODEL.tag,
                            "size": 4_683_087_332,
                            "digest": VERIFIED_LARGE_MODEL.digest,
                        },
                    ]
                },
            )
        if path == "/api/ps":
            return httpx.Response(200, json={"models": list(resident.values())})
        if path == "/api/generate":
            body = json.loads(request.content.decode("utf-8"))
            tag = str(body["model"])
            if body.get("keep_alive") == 0:
                unload_calls.append(tag)
                resident.pop(tag, None)
                return httpx.Response(200, json={"model": tag, "response": "", "done": True})
            gen_calls.append(tag)
            return httpx.Response(200, json={"model": tag, "response": "ok", "done": True})
        return httpx.Response(404)

    cfg = build_p1a_single_residency_config()
    transport = OllamaHttpTransport(
        OllamaTransportConfig(base_url=cfg.ollama_base_url),
        transport=httpx.MockTransport(handler),
        telemetry_source=TelemetrySource.SIMULATED,
    )

    # Case 1: P1-A switch passes pre-eviction, evicts small, then post-eviction VRAM is too low
    guard_post_fail = ResourceGuard(
        ram_provider=FakeRamProvider(
            [
                HostRamSnapshot(avail_bytes=3000 * MIB),
                HostRamSnapshot(avail_bytes=3000 * MIB),
            ]
        ),
        vram_provider=FakeVramProvider(
            [
                GpuVramSnapshot(free_mib=6000, total_mib=8188),
                GpuVramSnapshot(free_mib=3000, total_mib=8188),  # insufficient for 7B post-eviction
            ]
        ),
    )
    with OllamaExecutor(
        cfg,
        transport=transport,
        resource_guard=guard_post_fail,
        eviction_verify_timeout_s=0.0,
        eviction_poll_interval_s=0.0,
    ) as ex:
        res = ex.execute(_req(VERIFIED_LARGE_MODEL))
        assert res.status == ExecutionStatus.FAILED
        assert res.error is not None
        assert res.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert "insufficient_gpu_vram" in res.error.message
        assert unload_calls == [VERIFIED_SMALL_MODEL.tag]
        assert gen_calls == []  # aborted safely before loading 7B
        assert res.overhead is not None and res.overhead.resource_guard_ns is not None

    # Case 2: P1-B coexistence denied pre-inference if host RAM missing -> no HTTP generate
    cfg_p1b = build_p1b_simultaneous_residency_config()
    transport_p1b = OllamaHttpTransport(
        OllamaTransportConfig(base_url=cfg_p1b.ollama_base_url),
        transport=httpx.MockTransport(handler),
        telemetry_source=TelemetrySource.SIMULATED,
    )
    guard_no_ram = ResourceGuard(
        ram_provider=FakeRamProvider([HostRamSnapshot(avail_bytes=None)]),
        vram_provider=FakeVramProvider([GpuVramSnapshot(free_mib=7000, total_mib=8188)]),
    )
    with OllamaExecutor(cfg_p1b, transport=transport_p1b, resource_guard=guard_no_ram) as ex_p1b:
        res_p1b = ex_p1b.execute(_req(VERIFIED_SMALL_MODEL))
        assert res_p1b.status == ExecutionStatus.FAILED
        assert res_p1b.error is not None
        assert res_p1b.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert "host_ram_unavailable" in res_p1b.error.message
        assert gen_calls == []
