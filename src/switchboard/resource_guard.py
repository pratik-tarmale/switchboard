"""Minimal injectable ResourceGuard for pre-inference and post-eviction safety checks.

Enforces conservative host RAM and GPU VRAM thresholds calibrated from Stage 0.1
and Stage 1B.3 measurements, distinguishes unavailable observations from zero,
separates warm reuse / cold load / post-eviction load / coexistence without
double-counting resident models, and never terminates unrelated processes or
unrelated Ollama models.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from pydantic import Field, StrictBool, StrictInt, model_validator

from switchboard.config import VERIFIED_LARGE_MODEL, VERIFIED_SMALL_MODEL
from switchboard.contracts import (
    InferenceRequest,
    ModelTier,
    ResidencyObservation,
    ResidencyRegime,
    ResidencyStatus,
    StrictContractModel,
)

MIB = 1024 * 1024


class ResourceTransitionKind(StrEnum):
    """Execution transition category evaluated by ResourceGuard."""

    WARM_REUSE = "warm_reuse"
    COLD_LOAD = "cold_load"
    POST_EVICTION_LOAD = "post_eviction_load"
    COEXISTENCE_LOAD = "coexistence_load"
    PRE_EVICTION_CHECK = "pre_eviction_check"


class ResourceDecisionReason(StrEnum):
    """Structured allow/deny reason codes."""

    ALLOWED = "allowed"
    INSUFFICIENT_HOST_RAM = "insufficient_host_ram"
    INSUFFICIENT_GPU_VRAM = "insufficient_gpu_vram"
    HOST_RAM_UNAVAILABLE = "host_ram_unavailable"
    GPU_VRAM_UNAVAILABLE = "gpu_vram_unavailable"
    RESIDENCY_UNKNOWN = "residency_unknown"
    RESIDENCY_CONFLICT = "residency_conflict"


class HostRamSnapshot(StrictContractModel):
    """Host physical RAM snapshot; missing measurements remain None (never 0)."""

    avail_bytes: StrictInt | None = Field(default=None, ge=0)
    total_bytes: StrictInt | None = Field(default=None, ge=0)
    memory_load_pct: StrictInt | None = Field(default=None, ge=0, le=100)
    probe_wall_ns: StrictInt | None = Field(default=None, ge=0)
    error: str | None = None

    @model_validator(mode="after")
    def _validate_ram_bounds(self) -> HostRamSnapshot:
        if (
            self.avail_bytes is not None
            and self.total_bytes is not None
            and self.avail_bytes > self.total_bytes
        ):
            raise ValueError("avail_bytes cannot exceed total_bytes")
        return self


class GpuVramSnapshot(StrictContractModel):
    """GPU dedicated VRAM snapshot; missing measurements remain None (never 0)."""

    free_mib: StrictInt | None = Field(default=None, ge=0)
    used_mib: StrictInt | None = Field(default=None, ge=0)
    total_mib: StrictInt | None = Field(default=None, ge=0)
    probe_wall_ns: StrictInt | None = Field(default=None, ge=0)
    error: str | None = None

    @model_validator(mode="after")
    def _validate_vram_bounds(self) -> GpuVramSnapshot:
        if (
            self.free_mib is not None
            and self.total_mib is not None
            and self.free_mib > self.total_mib
        ):
            raise ValueError("free_mib cannot exceed total_mib")
        if (
            self.used_mib is not None
            and self.total_mib is not None
            and self.used_mib > self.total_mib
        ):
            raise ValueError("used_mib cannot exceed total_mib")
        return self


class ResourceSnapshot(StrictContractModel):
    """Combined RAM, VRAM, and Ollama residency observation."""

    observed_at_utc: datetime | None = None
    host_ram: HostRamSnapshot
    gpu_vram: GpuVramSnapshot
    residency: ResidencyObservation


class ResourceDecision(StrictContractModel):
    """Structured allow/deny verdict produced by ResourceGuard."""

    allowed: StrictBool
    transition: ResourceTransitionKind
    reason: ResourceDecisionReason
    message: str = Field(min_length=1)
    required_ram_bytes: StrictInt = Field(ge=0)
    required_vram_mib: StrictInt = Field(ge=0)
    avail_ram_bytes: StrictInt | None = Field(default=None, ge=0)
    free_vram_mib: StrictInt | None = Field(default=None, ge=0)
    snapshot: ResourceSnapshot

    @model_validator(mode="after")
    def _validate_decision_consistency(self) -> ResourceDecision:
        if self.allowed and self.reason != ResourceDecisionReason.ALLOWED:
            raise ValueError("allowed=True requires reason == ALLOWED")
        if not self.allowed and self.reason == ResourceDecisionReason.ALLOWED:
            raise ValueError("allowed=False cannot use reason == ALLOWED")
        return self


class ResourcePolicy(StrictContractModel):
    """Conservative thresholds derived from Stage 0.1 & 1B.3 measured baselines.

    Measured deltas (``num_ctx=2048``):
    - ``qwen2.5:1.5b-instruct-q4_K_M``: ~1170 MiB VRAM, ~0.52-0.67 GiB host RAM
    - ``qwen2.5:7b-instruct-q4_K_M``: ~4536 MiB VRAM, ~0.55-0.85 GiB host RAM
    """

    small_required_free_vram_mib: StrictInt = Field(default=1450, ge=0)
    large_required_free_vram_mib: StrictInt = Field(default=4850, ge=0)
    small_required_avail_ram_bytes: StrictInt = Field(default=1280 * MIB, ge=0)
    large_required_avail_ram_bytes: StrictInt = Field(default=1536 * MIB, ge=0)
    min_warm_free_vram_mib: StrictInt = Field(default=256, ge=0)
    min_warm_avail_ram_bytes: StrictInt = Field(default=1024 * MIB, ge=0)
    require_ram_measurement: StrictBool = Field(default=True)
    require_vram_measurement: StrictBool = Field(default=True)

    def required_vram_mib(self, tier: ModelTier) -> int:
        return (
            self.small_required_free_vram_mib
            if tier == ModelTier.SMALL
            else self.large_required_free_vram_mib
        )

    def required_ram_bytes(self, tier: ModelTier) -> int:
        return (
            self.small_required_avail_ram_bytes
            if tier == ModelTier.SMALL
            else self.large_required_avail_ram_bytes
        )


@runtime_checkable
class HostRamProvider(Protocol):
    """Injectable host RAM snapshot provider."""

    def read_ram(self) -> HostRamSnapshot: ...


@runtime_checkable
class GpuVramProvider(Protocol):
    """Injectable GPU VRAM snapshot provider."""

    def read_vram(self) -> GpuVramSnapshot: ...


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class Win32HostRamProvider:
    """Read host physical memory via Win32 GlobalMemoryStatusEx without failing loudly."""

    def read_ram(self) -> HostRamSnapshot:
        t0_ns = time.perf_counter_ns()
        if sys.platform != "win32":
            return HostRamSnapshot(
                probe_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                error=f"Win32 RAM probe unsupported on {sys.platform}",
            )
        try:
            mem = _MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            ok = bool(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)))
            elapsed_ns = max(0, time.perf_counter_ns() - t0_ns)
            if not ok:
                return HostRamSnapshot(
                    probe_wall_ns=elapsed_ns,
                    error="GlobalMemoryStatusEx returned False",
                )
            return HostRamSnapshot(
                avail_bytes=int(mem.ullAvailPhys),
                total_bytes=int(mem.ullTotalPhys),
                memory_load_pct=int(mem.dwMemoryLoad),
                probe_wall_ns=elapsed_ns,
            )
        except Exception as exc:
            return HostRamSnapshot(
                probe_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                error=f"Host RAM probe error: {type(exc).__name__}",
            )


class NvidiaSmiVramProvider:
    """Read GPU dedicated VRAM via ``nvidia-smi`` without raising on probe failure."""

    def __init__(self, *, timeout_s: float = 5.0) -> None:
        self.timeout_s = timeout_s

    def read_vram(self) -> GpuVramSnapshot:
        t0_ns = time.perf_counter_ns()
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=memory.total,memory.used,memory.free",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=self.timeout_s,
            ).strip()
            elapsed_ns = max(0, time.perf_counter_ns() - t0_ns)
            first_line = out.splitlines()[0].strip()
            total_s, used_s, free_s = [part.strip() for part in first_line.split(",")]
            return GpuVramSnapshot(
                total_mib=int(total_s),
                used_mib=int(used_s),
                free_mib=int(free_s),
                probe_wall_ns=elapsed_ns,
            )
        except Exception as exc:
            return GpuVramSnapshot(
                probe_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                error=f"GPU VRAM probe error: {type(exc).__name__}",
            )


class ResourceGuard:
    """Evaluates whether an inference or model load has safe host RAM & GPU VRAM headroom."""

    def __init__(
        self,
        *,
        ram_provider: HostRamProvider | None = None,
        vram_provider: GpuVramProvider | None = None,
        policy: ResourcePolicy | None = None,
        approved_tags: frozenset[str] | None = None,
    ) -> None:
        self._ram_provider: HostRamProvider = (
            ram_provider if ram_provider is not None else Win32HostRamProvider()
        )
        self._vram_provider: GpuVramProvider = (
            vram_provider if vram_provider is not None else NvidiaSmiVramProvider()
        )
        self.policy = policy or ResourcePolicy()
        self.approved_tags = approved_tags or frozenset(
            {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag}
        )

    @classmethod
    def create_default(cls, policy: ResourcePolicy | None = None) -> ResourceGuard:
        """Build default local Windows + NVIDIA GPU ResourceGuard."""
        return cls(
            ram_provider=Win32HostRamProvider(),
            vram_provider=NvidiaSmiVramProvider(),
            policy=policy,
        )

    def _safe_snapshot(self, residency: ResidencyObservation) -> ResourceSnapshot:
        ram_t0 = time.perf_counter_ns()
        try:
            ram = self._ram_provider.read_ram()
            if ram.probe_wall_ns is None:
                ram = ram.model_copy(
                    update={"probe_wall_ns": max(0, time.perf_counter_ns() - ram_t0)}
                )
        except Exception as exc:
            ram = HostRamSnapshot(
                probe_wall_ns=max(0, time.perf_counter_ns() - ram_t0),
                error=f"RAM provider raised {type(exc).__name__}",
            )

        vram_t0 = time.perf_counter_ns()
        try:
            vram = self._vram_provider.read_vram()
            if vram.probe_wall_ns is None:
                vram = vram.model_copy(
                    update={"probe_wall_ns": max(0, time.perf_counter_ns() - vram_t0)}
                )
        except Exception as exc:
            vram = GpuVramSnapshot(
                probe_wall_ns=max(0, time.perf_counter_ns() - vram_t0),
                error=f"VRAM provider raised {type(exc).__name__}",
            )

        return ResourceSnapshot(
            observed_at_utc=datetime.now(UTC),
            host_ram=ram,
            gpu_vram=vram,
            residency=residency,
        )

    def _evaluate_headroom(
        self,
        *,
        snapshot: ResourceSnapshot,
        transition: ResourceTransitionKind,
        required_ram_bytes: int,
        required_vram_mib: int,
    ) -> ResourceDecision:
        ram_avail = snapshot.host_ram.avail_bytes
        vram_free = snapshot.gpu_vram.free_mib

        if ram_avail is None:
            if self.policy.require_ram_measurement:
                return ResourceDecision(
                    allowed=False,
                    transition=transition,
                    reason=ResourceDecisionReason.HOST_RAM_UNAVAILABLE,
                    message=snapshot.host_ram.error or "Host available RAM measurement unavailable",
                    required_ram_bytes=required_ram_bytes,
                    required_vram_mib=required_vram_mib,
                    avail_ram_bytes=None,
                    free_vram_mib=vram_free,
                    snapshot=snapshot,
                )
        elif ram_avail < required_ram_bytes:
            return ResourceDecision(
                allowed=False,
                transition=transition,
                reason=ResourceDecisionReason.INSUFFICIENT_HOST_RAM,
                message=(
                    f"Available host RAM ({ram_avail} B) below required threshold "
                    f"({required_ram_bytes} B) for {transition.value}"
                ),
                required_ram_bytes=required_ram_bytes,
                required_vram_mib=required_vram_mib,
                avail_ram_bytes=ram_avail,
                free_vram_mib=vram_free,
                snapshot=snapshot,
            )

        if vram_free is None:
            if self.policy.require_vram_measurement:
                return ResourceDecision(
                    allowed=False,
                    transition=transition,
                    reason=ResourceDecisionReason.GPU_VRAM_UNAVAILABLE,
                    message=snapshot.gpu_vram.error or "GPU free VRAM measurement unavailable",
                    required_ram_bytes=required_ram_bytes,
                    required_vram_mib=required_vram_mib,
                    avail_ram_bytes=ram_avail,
                    free_vram_mib=None,
                    snapshot=snapshot,
                )
        elif vram_free < required_vram_mib:
            return ResourceDecision(
                allowed=False,
                transition=transition,
                reason=ResourceDecisionReason.INSUFFICIENT_GPU_VRAM,
                message=(
                    f"Free GPU VRAM ({vram_free} MiB) below required threshold "
                    f"({required_vram_mib} MiB) for {transition.value}"
                ),
                required_ram_bytes=required_ram_bytes,
                required_vram_mib=required_vram_mib,
                avail_ram_bytes=ram_avail,
                free_vram_mib=vram_free,
                snapshot=snapshot,
            )

        return ResourceDecision(
            allowed=True,
            transition=transition,
            reason=ResourceDecisionReason.ALLOWED,
            message=f"Resource headroom verified for {transition.value}",
            required_ram_bytes=required_ram_bytes,
            required_vram_mib=required_vram_mib,
            avail_ram_bytes=ram_avail,
            free_vram_mib=vram_free,
            snapshot=snapshot,
        )

    def check_before_inference(
        self,
        request: InferenceRequest,
        residency: ResidencyObservation,
        *,
        regime: ResidencyRegime,
        other_approved_tag: str | None = None,
    ) -> ResourceDecision:
        """Evaluate resource safety before inference (or before P1-A eviction).

        Does not double-count resident models: ``avail_bytes`` and ``free_mib``
        already reflect resident models, so ``WARM_REUSE`` only checks warm safety
        floors while ``COLD_LOAD`` and ``COEXISTENCE_LOAD`` only require headroom
        for the incoming target model.
        """
        snapshot = self._safe_snapshot(residency)
        if residency.status == ResidencyStatus.UNKNOWN:
            return ResourceDecision(
                allowed=False,
                transition=ResourceTransitionKind.COLD_LOAD,
                reason=ResourceDecisionReason.RESIDENCY_UNKNOWN,
                message="Cannot verify resource safety when model residency is UNKNOWN",
                required_ram_bytes=self.policy.required_ram_bytes(request.model.tier),
                required_vram_mib=self.policy.required_vram_mib(request.model.tier),
                avail_ram_bytes=snapshot.host_ram.avail_bytes,
                free_vram_mib=snapshot.gpu_vram.free_mib,
                snapshot=snapshot,
            )

        other_resident = other_approved_tag is not None and any(
            m.name == other_approved_tag for m in residency.resident_models
        )

        # In P1-A, if the other approved model is resident, validate provider health and warm
        # host RAM/VRAM floor before evicting; full target VRAM check runs in check_post_eviction.
        if regime == ResidencyRegime.SINGLE_MODEL and other_resident:
            return self._evaluate_headroom(
                snapshot=snapshot,
                transition=ResourceTransitionKind.PRE_EVICTION_CHECK,
                required_ram_bytes=self.policy.min_warm_avail_ram_bytes,
                required_vram_mib=self.policy.min_warm_free_vram_mib,
            )

        if residency.status == ResidencyStatus.RESIDENT:
            return self._evaluate_headroom(
                snapshot=snapshot,
                transition=ResourceTransitionKind.WARM_REUSE,
                required_ram_bytes=self.policy.min_warm_avail_ram_bytes,
                required_vram_mib=self.policy.min_warm_free_vram_mib,
            )

        # Target is not resident: distinguish coexistence (other approved resident in P1-B) vs cold.
        transition = (
            ResourceTransitionKind.COEXISTENCE_LOAD
            if other_resident
            else ResourceTransitionKind.COLD_LOAD
        )
        return self._evaluate_headroom(
            snapshot=snapshot,
            transition=transition,
            required_ram_bytes=self.policy.required_ram_bytes(request.model.tier),
            required_vram_mib=self.policy.required_vram_mib(request.model.tier),
        )

    def check_post_eviction(
        self,
        request: InferenceRequest,
        verified_residency: ResidencyObservation,
        *,
        evicted_model_tag: str,
    ) -> ResourceDecision:
        """Verify headroom after P1-A eviction has freed the previous model's VRAM."""
        snapshot = self._safe_snapshot(verified_residency)
        req_ram = self.policy.required_ram_bytes(request.model.tier)
        req_vram = self.policy.required_vram_mib(request.model.tier)

        if verified_residency.status == ResidencyStatus.UNKNOWN:
            return ResourceDecision(
                allowed=False,
                transition=ResourceTransitionKind.POST_EVICTION_LOAD,
                reason=ResourceDecisionReason.RESIDENCY_UNKNOWN,
                message="Post-eviction residency is UNKNOWN; aborting before model load",
                required_ram_bytes=req_ram,
                required_vram_mib=req_vram,
                avail_ram_bytes=snapshot.host_ram.avail_bytes,
                free_vram_mib=snapshot.gpu_vram.free_mib,
                snapshot=snapshot,
            )

        if any(m.name == evicted_model_tag for m in verified_residency.resident_models):
            return ResourceDecision(
                allowed=False,
                transition=ResourceTransitionKind.POST_EVICTION_LOAD,
                reason=ResourceDecisionReason.RESIDENCY_CONFLICT,
                message=(
                    f"Evicted model '{evicted_model_tag}' still present during post-eviction check"
                ),
                required_ram_bytes=req_ram,
                required_vram_mib=req_vram,
                avail_ram_bytes=snapshot.host_ram.avail_bytes,
                free_vram_mib=snapshot.gpu_vram.free_mib,
                snapshot=snapshot,
            )

        return self._evaluate_headroom(
            snapshot=snapshot,
            transition=ResourceTransitionKind.POST_EVICTION_LOAD,
            required_ram_bytes=req_ram,
            required_vram_mib=req_vram,
        )
