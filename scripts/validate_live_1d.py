"""Bounded Stage 1D live validation using ResourceGuard and OllamaExecutor."""

from __future__ import annotations

import json
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    ModelIdentity,
    ResidencyObservation,
    ResidencyRegime,
    ResidencyStatus,
    TelemetrySource,
)
from switchboard.executors import OllamaExecutor
from switchboard.executors.ollama_transport import OllamaHttpTransport, OllamaTransportConfig
from switchboard.resource_guard import (
    MIB,
    GpuVramSnapshot,
    HostRamSnapshot,
    NvidiaSmiVramProvider,
    ResourceDecision,
    ResourceGuard,
    Win32HostRamProvider,
)

APPROVED_TAGS = frozenset({VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag})


class RecordingResourceGuard(ResourceGuard):
    """ResourceGuard wrapper that captures every decision and probe latency made."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.recorded_decisions: list[ResourceDecision] = []

    def check_before_inference(
        self,
        request: InferenceRequest,
        residency: ResidencyObservation,
        *,
        regime: ResidencyRegime,
        other_approved_tag: str | None = None,
    ) -> ResourceDecision:
        dec = super().check_before_inference(
            request,
            residency,
            regime=regime,
            other_approved_tag=other_approved_tag,
        )
        self.recorded_decisions.append(dec)
        return dec

    def check_post_eviction(
        self,
        request: InferenceRequest,
        verified_residency: ResidencyObservation,
        *,
        evicted_model_tag: str,
    ) -> ResourceDecision:
        dec = super().check_post_eviction(
            request,
            verified_residency,
            evicted_model_tag=evicted_model_tag,
        )
        self.recorded_decisions.append(dec)
        return dec


class _StaticRamProvider:
    def __init__(self, snap: HostRamSnapshot) -> None:
        self._snap = snap

    def read_ram(self) -> HostRamSnapshot:
        return self._snap


class _StaticVramProvider:
    def __init__(self, snap: GpuVramSnapshot) -> None:
        self._snap = snap

    def read_vram(self) -> GpuVramSnapshot:
        return self._snap


def cleanup_approved_models(
    transport: OllamaHttpTransport,
    *,
    verify_timeout_s: float = 5.0,
) -> list[dict[str, Any]]:
    """Unload ONLY approved Switchboard models and verify absence via /api/ps."""
    ps_res = transport.get_ps()
    if not ps_res.ok or ps_res.data is None:
        return [{"ok": False, "error": "Unable to read /api/ps during cleanup"}]
    unloaded: list[dict[str, Any]] = []
    for model in ps_res.data.models:
        if model.name in APPROVED_TAGS:
            res = transport.post_unload(model.name)
            unloaded.append(
                {
                    "model": model.name,
                    "ok": res.ok,
                    "client_wall_ms": round(res.client_wall_ns / 1_000_000, 3),
                }
            )
    if unloaded:
        deadline = time.monotonic() + verify_timeout_s
        while time.monotonic() < deadline:
            ps_check = transport.get_ps()
            if (
                ps_check.ok
                and ps_check.data is not None
                and not any(m.name in APPROVED_TAGS for m in ps_check.data.models)
            ):
                break
            time.sleep(0.05)
    return unloaded


def make_request(
    *,
    request_id: str,
    step_id: str,
    model: ModelIdentity,
    nonce: str,
) -> InferenceRequest:
    return InferenceRequest(
        request_id=request_id,
        step_id=step_id,
        model=model,
        prompt=(
            f"[STAGE1D={nonce}] State two concise policy requirements for college "
            "exam eligibility in plain text."
        ),
        config=InferenceConfig(
            num_ctx=2048,
            num_predict=64,
            temperature=0.0,
            seed=42,
            keep_alive="5m",
            timeout_s=60.0,
        ),
    )


def run_injected_rejection_checks() -> list[dict[str, Any]]:
    """Verify ResourceGuard rejection via injected providers & MockTransport only."""
    cfg = build_p1a_single_residency_config()

    def mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": VERIFIED_SMALL_MODEL.tag,
                            "size": 986_061_892,
                            "digest": VERIFIED_SMALL_MODEL.digest,
                        }
                    ]
                },
            )
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(500)

    checks: list[dict[str, Any]] = []
    for label, ram_snap, vram_snap in (
        (
            "injected_insufficient_ram",
            HostRamSnapshot(avail_bytes=800 * MIB, total_bytes=16 * 1024 * MIB),
            GpuVramSnapshot(free_mib=7000, used_mib=1000, total_mib=8188),
        ),
        (
            "injected_insufficient_vram",
            HostRamSnapshot(avail_bytes=3500 * MIB, total_bytes=16 * 1024 * MIB),
            GpuVramSnapshot(free_mib=900, used_mib=7288, total_mib=8188),
        ),
    ):
        guard = RecordingResourceGuard(
            ram_provider=_StaticRamProvider(ram_snap),
            vram_provider=_StaticVramProvider(vram_snap),
        )
        transport = OllamaHttpTransport(
            OllamaTransportConfig(base_url=cfg.ollama_base_url),
            transport=httpx.MockTransport(mock_handler),
            telemetry_source=TelemetrySource.SIMULATED,
        )
        with OllamaExecutor(cfg, transport=transport, resource_guard=guard) as ex:
            res = ex.execute(
                make_request(
                    request_id="1d-injected",
                    step_id=label,
                    model=VERIFIED_SMALL_MODEL,
                    nonce=label,
                )
            )
        checks.append(
            {
                "step_id": label,
                "is_simulated": res.is_simulated,
                "status": res.status.value,
                "error_kind": res.error.kind.value if res.error else None,
                "error_message": res.error.message if res.error else None,
                "decision": guard.recorded_decisions[-1].model_dump(mode="json")
                if guard.recorded_decisions
                else None,
            }
        )
    return checks


def main() -> int:
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_jsonl = Path(f"bench/results/stage1d_live_{run_id}.jsonl")
    out_summary = Path(f"bench/results/stage1d_summary_{run_id}.json")
    if out_jsonl.exists() or out_summary.exists():
        raise FileExistsError(f"Refusing to overwrite existing Stage 1D artifacts for {run_id}")
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    p1a_cfg = build_p1a_single_residency_config()
    p1b_cfg = build_p1b_simultaneous_residency_config()
    transport = OllamaHttpTransport(
        OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url, total_deadline_s=90.0),
        telemetry_source=TelemetrySource.MEASURED,
    )
    ram_probe = Win32HostRamProvider()
    vram_probe = NvidiaSmiVramProvider()
    guard = RecordingResourceGuard(ram_provider=ram_probe, vram_provider=vram_probe)

    preflight_ram = ram_probe.read_ram()
    preflight_vram = vram_probe.read_vram()
    preflight: dict[str, Any] = {
        "run_id": run_id,
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "ram": preflight_ram.model_dump(mode="json"),
        "gpu": preflight_vram.model_dump(mode="json"),
    }

    rows: list[dict[str, Any]] = []
    initial_cleanup: list[dict[str, Any]] = []
    between_cleanup: list[dict[str, Any]] = []
    final_cleanup: list[dict[str, Any]] = []

    try:
        ver_res = transport.get_version()
        ps_res = transport.get_ps()
        tags_res = transport.get_tags()
        preflight["ollama_version"] = ver_res.data.version if ver_res.ok and ver_res.data else None
        preflight["ps_ok"] = ps_res.ok
        preflight["tags_ok"] = tags_res.ok

        if (
            not ver_res.ok
            or not ps_res.ok
            or ps_res.data is None
            or not tags_res.ok
            or tags_res.data is None
        ):
            preflight["passed"] = False
            preflight["abort_reason"] = "Ollama health, /api/ps, or /api/tags failed preflight"
            out_summary.write_text(json.dumps({"preflight": preflight}, indent=2), encoding="utf-8")
            return 2

        unrelated = [m.name for m in ps_res.data.models if m.name not in APPROVED_TAGS]
        if unrelated:
            preflight["passed"] = False
            preflight["abort_reason"] = f"Unrelated active workloads present: {unrelated}"
            out_summary.write_text(json.dumps({"preflight": preflight}, indent=2), encoding="utf-8")
            return 2

        installed = {m.name: m.digest for m in tags_res.data.models}
        for m in (VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL):
            if installed.get(m.tag) != m.digest:
                preflight["passed"] = False
                preflight["abort_reason"] = f"Digest mismatch for {m.tag}"
                out_summary.write_text(
                    json.dumps({"preflight": preflight}, indent=2), encoding="utf-8"
                )
                return 2
        preflight["passed"] = True

        initial_cleanup = cleanup_approved_models(transport)
        ex_p1a = OllamaExecutor(p1a_cfg, transport=transport, resource_guard=guard)
        ex_p1b = OllamaExecutor(p1b_cfg, transport=transport, resource_guard=guard)

        plan: list[tuple[str, str, OllamaExecutor, ModelIdentity, set[str]]] = [
            ("1_p1a", "P1-A", ex_p1a, VERIFIED_SMALL_MODEL, {VERIFIED_SMALL_MODEL.tag}),
            ("1_p1a", "P1-A", ex_p1a, VERIFIED_SMALL_MODEL, {VERIFIED_SMALL_MODEL.tag}),
            ("1_p1a", "P1-A", ex_p1a, VERIFIED_LARGE_MODEL, {VERIFIED_LARGE_MODEL.tag}),
            ("1_p1a", "P1-A", ex_p1a, VERIFIED_SMALL_MODEL, {VERIFIED_SMALL_MODEL.tag}),
            ("2_p1b", "P1-B", ex_p1b, VERIFIED_SMALL_MODEL, {VERIFIED_SMALL_MODEL.tag}),
            (
                "2_p1b",
                "P1-B",
                ex_p1b,
                VERIFIED_LARGE_MODEL,
                {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag},
            ),
            (
                "2_p1b",
                "P1-B",
                ex_p1b,
                VERIFIED_SMALL_MODEL,
                {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag},
            ),
            (
                "2_p1b",
                "P1-B",
                ex_p1b,
                VERIFIED_LARGE_MODEL,
                {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag},
            ),
        ]

        consecutive_failures = 0
        with out_jsonl.open("w", encoding="utf-8") as fh:
            for idx, (suite, regime, executor, model, expected_after) in enumerate(plan, start=1):
                if suite == "2_p1b" and idx == 5:
                    between_cleanup = cleanup_approved_models(transport)

                step_id = f"{regime.lower()}-step-{idx}-{model.tier.value}"
                dec_start = len(guard.recorded_decisions)
                ram_before = ram_probe.read_ram()
                vram_before = vram_probe.read_vram()
                res = executor.execute(
                    make_request(
                        request_id=f"1d-{run_id}",
                        step_id=step_id,
                        model=model,
                        nonce=f"{run_id}-{idx}",
                    )
                )
                ram_after = ram_probe.read_ram()
                vram_after = vram_probe.read_vram()
                step_decisions = guard.recorded_decisions[dec_start:]

                actual_approved_after = {
                    m.name for m in res.residency_after.resident_models if m.name in APPROVED_TAGS
                }
                experimental_valid = (
                    res.status == ExecutionStatus.SUCCEEDED
                    and not res.is_simulated
                    and res.residency_before.status != ResidencyStatus.UNKNOWN
                    and res.residency_after.status != ResidencyStatus.UNKNOWN
                    and actual_approved_after == expected_after
                    and all(d.allowed for d in step_decisions)
                )

                row: dict[str, Any] = {
                    "run_id": run_id,
                    "timestamp_utc": datetime.now(UTC).isoformat(),
                    "suite": suite,
                    "regime": regime,
                    "step_id": step_id,
                    "model_tag": model.tag,
                    "experimental_valid": experimental_valid,
                    "expected_resident_after": sorted(expected_after),
                    "actual_resident_after": sorted(actual_approved_after),
                    "resource_decisions": [d.model_dump(mode="json") for d in step_decisions],
                    "ram_before": ram_before.model_dump(mode="json"),
                    "ram_after": ram_after.model_dump(mode="json"),
                    "vram_before": vram_before.model_dump(mode="json"),
                    "vram_after": vram_after.model_dump(mode="json"),
                    "result": res.model_dump(mode="json"),
                }
                fh.write(json.dumps(row) + "\n")
                fh.flush()
                rows.append(row)

                if res.status != ExecutionStatus.SUCCEEDED:
                    consecutive_failures += 1
                    if consecutive_failures >= 2:
                        raise RuntimeError("Stopping safely after 2 consecutive live failures")
                else:
                    consecutive_failures = 0
    finally:
        final_cleanup = cleanup_approved_models(transport)
        ps_end = transport.get_ps()
        transport.close()

    injected_rejections = run_injected_rejection_checks()
    all_decisions = guard.recorded_decisions
    ram_probe_ms = [
        d.snapshot.host_ram.probe_wall_ns / 1_000_000
        for d in all_decisions
        if d.snapshot.host_ram.probe_wall_ns is not None
    ]
    vram_probe_ms = [
        d.snapshot.gpu_vram.probe_wall_ns / 1_000_000
        for d in all_decisions
        if d.snapshot.gpu_vram.probe_wall_ns is not None
    ]
    rg_overhead_ms = [
        r["result"]["overhead"]["resource_guard_ns"] / 1_000_000
        for r in rows
        if r["result"].get("overhead")
        and r["result"]["overhead"].get("resource_guard_ns") is not None
    ]

    summary = {
        "run_id": run_id,
        "jsonl_path": str(out_jsonl).replace("\\", "/"),
        "summary_path": str(out_summary).replace("\\", "/"),
        "preflight": preflight,
        "initial_cleanup": initial_cleanup,
        "between_cleanup": between_cleanup,
        "final_cleanup": final_cleanup,
        "resident_after_final_cleanup": (
            [m.name for m in ps_end.data.models] if ps_end.ok and ps_end.data else None
        ),
        "total_live_observations": len(rows),
        "all_live_experimental_valid": all(r["experimental_valid"] for r in rows),
        "probe_latency_ms": {
            "ram_probe_n": len(ram_probe_ms),
            "ram_probe_median_ms": round(statistics.median(ram_probe_ms), 3)
            if ram_probe_ms
            else None,
            "ram_probe_max_ms": round(max(ram_probe_ms), 3) if ram_probe_ms else None,
            "vram_probe_n": len(vram_probe_ms),
            "vram_probe_median_ms": round(statistics.median(vram_probe_ms), 3)
            if vram_probe_ms
            else None,
            "vram_probe_max_ms": round(max(vram_probe_ms), 3) if vram_probe_ms else None,
            "resource_guard_step_median_ms": round(statistics.median(rg_overhead_ms), 3)
            if rg_overhead_ms
            else None,
        },
        "live_steps": [
            {
                "step_id": r["step_id"],
                "regime": r["regime"],
                "transitions": [d["transition"] for d in r["resource_decisions"]],
                "decisions": [d["reason"] for d in r["resource_decisions"]],
                "evicted": r["result"]["overhead"]["evicted_model_tags"],
                "resource_guard_ms": round(
                    r["result"]["overhead"]["resource_guard_ns"] / 1_000_000, 3
                ),
                "inference_http_ms": round(
                    r["result"]["overhead"]["inference_http_ns"] / 1_000_000, 3
                ),
                "executor_total_wall_ms": round(
                    r["result"]["overhead"]["executor_total_wall_ns"] / 1_000_000, 3
                ),
                "avail_ram_gib_after": round(r["ram_after"]["avail_bytes"] / (1024**3), 4)
                if r["ram_after"].get("avail_bytes") is not None
                else None,
                "vram_used_mib_after": r["vram_after"].get("used_mib"),
                "experimental_valid": r["experimental_valid"],
            }
            for r in rows
        ],
        "injected_rejection_checks": injected_rejections,
        "final_ram": ram_probe.read_ram().model_dump(mode="json"),
        "final_gpu": vram_probe.read_vram().model_dump(mode="json"),
    }
    out_summary.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["all_live_experimental_valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
