"""Bounded Stage 1B.3 live validation runner using OllamaExecutor."""

from __future__ import annotations

import ctypes
import json
import statistics
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    SwitchboardConfig,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ResidencyStatus,
    TelemetrySource,
)
from switchboard.executors import OllamaExecutor
from switchboard.executors.ollama_transport import OllamaHttpTransport, OllamaTransportConfig

MIN_PREFLIGHT_RAM_GIB = 1.5
MIN_PREFLIGHT_VRAM_MIB = 6000
MIN_SAFE_RAM_BYTES = 1024 * 1024 * 1024  # 1.0 GiB
APPROVED_TAGS = frozenset({VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag})


class MEMORYSTATUSEX(ctypes.Structure):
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


def get_ram_snapshot() -> dict[str, Any]:
    mem = MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ok = ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))
    return {
        "ok": bool(ok),
        "memory_load_pct": int(mem.dwMemoryLoad),
        "total_phys_bytes": int(mem.ullTotalPhys),
        "avail_phys_bytes": int(mem.ullAvailPhys),
        "avail_phys_gib": round(mem.ullAvailPhys / (1024**3), 4),
    }


def get_gpu_snapshot() -> dict[str, Any]:
    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=5,
        ).strip()
        total_s, used_s, free_s, util_s, temp_s = [x.strip() for x in out.split(",")]
        return {
            "ok": True,
            "vram_total_mib": int(total_s),
            "vram_used_mib": int(used_s),
            "vram_free_mib": int(free_s),
            "gpu_util_pct": int(util_s),
            "gpu_temp_c": int(temp_s),
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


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
            if ps_check.ok and ps_check.data is not None:
                remaining = [m.name for m in ps_check.data.models if m.name in APPROVED_TAGS]
                if not remaining:
                    break
            time.sleep(0.05)
    return unloaded


def make_request(
    *,
    request_id: str,
    step_id: str,
    model: ModelIdentity,
    num_ctx: int = 2048,
    nonce: str = "1b3",
) -> InferenceRequest:
    return InferenceRequest(
        request_id=request_id,
        step_id=step_id,
        model=model,
        prompt=(
            f"[LIVE_CHECK={nonce}] State two concise requirements for university exam "
            "attendance eligibility in plain text."
        ),
        config=InferenceConfig(
            num_ctx=num_ctx,
            num_predict=64,
            temperature=0.0,
            seed=42,
            keep_alive="5m",
            timeout_s=60.0,
        ),
    )


def evaluate_experimental_validity(
    *,
    result: InferenceResult,
    expected_succeeded: bool,
    expected_resident_tags_after: set[str] | None,
) -> tuple[bool, list[str]]:
    """Distinguish inference success from residency/experimental validity."""
    reasons: list[str] = []
    if expected_succeeded:
        if result.status != ExecutionStatus.SUCCEEDED:
            reasons.append(f"inference_failed:{result.error.kind if result.error else 'unknown'}")
        if result.is_simulated:
            reasons.append("unexpected_simulated_flag")
        if result.residency_before.status == ResidencyStatus.UNKNOWN:
            reasons.append("residency_before_unknown")
        if result.residency_after.status == ResidencyStatus.UNKNOWN:
            reasons.append("residency_after_unknown")
        if expected_resident_tags_after is not None:
            actual_approved_after = {
                m.name for m in result.residency_after.resident_models if m.name in APPROVED_TAGS
            }
            if actual_approved_after != expected_resident_tags_after:
                reasons.append(
                    f"unexpected_approved_residency_after:"
                    f"expected={sorted(expected_resident_tags_after)},"
                    f"actual={sorted(actual_approved_after)}"
                )
        for m in result.residency_after.resident_models:
            if (
                m.name in APPROVED_TAGS
                and m.gpu_offload_ratio is not None
                and m.gpu_offload_ratio < 0.999
            ):
                reasons.append(f"partial_cpu_offload:{m.name}={m.gpu_offload_ratio}")
    elif result.status != ExecutionStatus.FAILED:
        reasons.append("negative_test_unexpectedly_succeeded")
    return len(reasons) == 0, reasons


def run_step(
    *,
    suite: str,
    regime: str,
    executor: OllamaExecutor,
    request: InferenceRequest,
    expected_succeeded: bool,
    expected_resident_tags_after: set[str] | None,
    fh: Any,
) -> dict[str, Any]:
    ram_before = get_ram_snapshot()
    gpu_before = get_gpu_snapshot()
    if ram_before["avail_phys_bytes"] < MIN_SAFE_RAM_BYTES:
        raise RuntimeError(
            f"Safety abort before {request.step_id}: available RAM "
            f"{ram_before['avail_phys_gib']} GiB < 1.0 GiB"
        )

    result = executor.execute(request)
    ram_after = get_ram_snapshot()
    gpu_after = get_gpu_snapshot()

    experimental_valid, validity_reasons = evaluate_experimental_validity(
        result=result,
        expected_succeeded=expected_succeeded,
        expected_resident_tags_after=expected_resident_tags_after,
    )

    overhead = result.overhead
    http_sum_ns = 0
    unaccounted_ns: int | None = None
    accounting_ok = True
    if overhead is not None:
        parts = (
            overhead.tags_check_ns,
            overhead.residency_before_ns,
            overhead.eviction_ns,
            overhead.eviction_verify_ns,
            overhead.inference_http_ns,
            overhead.residency_after_ns,
        )
        http_sum_ns = sum(v for v in parts if v is not None)
        unaccounted_ns = overhead.executor_total_wall_ns - http_sum_ns
        accounting_ok = unaccounted_ns >= 0

    row: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "suite": suite,
        "regime": regime,
        "step_id": request.step_id,
        "model_tag": request.model.tag,
        "expected_succeeded": expected_succeeded,
        "inference_succeeded": result.status == ExecutionStatus.SUCCEEDED,
        "experimental_valid": experimental_valid,
        "validity_reasons": validity_reasons,
        "cumulative_http_sum_ns": http_sum_ns,
        "unaccounted_overhead_ns": unaccounted_ns,
        "cumulative_accounting_ok": accounting_ok,
        "ram_before": ram_before,
        "ram_after": ram_after,
        "gpu_before": gpu_before,
        "gpu_after": gpu_after,
        "result": result.model_dump(mode="json"),
    }
    fh.write(json.dumps(row) + "\n")
    fh.flush()
    return row


def median_ms(ns_values: list[int | None]) -> float | None:
    clean = [v / 1_000_000 for v in ns_values if v is not None]
    return round(statistics.median(clean), 3) if clean else None


def main() -> int:
    out_jsonl = Path("bench/results/stage1b3_live.jsonl")
    out_summary = Path("bench/results/stage1b3_summary.json")
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    p1a_cfg = build_p1a_single_residency_config()
    p1b_cfg = build_p1b_simultaneous_residency_config()
    transport = OllamaHttpTransport(
        OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url, total_deadline_s=90.0),
        telemetry_source=TelemetrySource.MEASURED,
    )

    preflight: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "ram": get_ram_snapshot(),
        "gpu": get_gpu_snapshot(),
    }
    rows: list[dict[str, Any]] = []
    initial_cleanup: list[dict[str, Any]] = []
    between_cleanup: list[dict[str, Any]] = []
    final_cleanup: list[dict[str, Any]] = []

    try:
        # Preflight checks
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
            or not tags_res.data
        ):
            preflight["passed"] = False
            preflight["abort_reason"] = "Ollama health, /api/ps, or /api/tags failed preflight"
            out_summary.write_text(json.dumps({"preflight": preflight}, indent=2), encoding="utf-8")
            print(json.dumps({"preflight": preflight}, indent=2))
            return 2

        if preflight["ram"]["avail_phys_gib"] < MIN_PREFLIGHT_RAM_GIB:
            preflight["passed"] = False
            preflight["abort_reason"] = "Insufficient available host RAM"
            out_summary.write_text(json.dumps({"preflight": preflight}, indent=2), encoding="utf-8")
            return 2

        if (
            not preflight["gpu"].get("ok")
            or preflight["gpu"]["vram_free_mib"] < MIN_PREFLIGHT_VRAM_MIB
        ):
            preflight["passed"] = False
            preflight["abort_reason"] = "Insufficient free GPU VRAM"
            out_summary.write_text(json.dumps({"preflight": preflight}, indent=2), encoding="utf-8")
            return 2

        unrelated_active = [m.name for m in ps_res.data.models if m.name not in APPROVED_TAGS]
        if unrelated_active:
            preflight["passed"] = False
            preflight["abort_reason"] = f"Unrelated active workloads present: {unrelated_active}"
            out_summary.write_text(json.dumps({"preflight": preflight}, indent=2), encoding="utf-8")
            return 2

        installed_map = {m.name: m.digest for m in tags_res.data.models}
        for approved in (VERIFIED_SMALL_MODEL, VERIFIED_LARGE_MODEL):
            if installed_map.get(approved.tag) != approved.digest:
                preflight["passed"] = False
                preflight["abort_reason"] = (
                    f"Installed digest mismatch for {approved.tag}: "
                    f"{installed_map.get(approved.tag)} != {approved.digest}"
                )
                out_summary.write_text(
                    json.dumps({"preflight": preflight}, indent=2), encoding="utf-8"
                )
                return 2

        preflight["installed_digests"] = {
            tag: installed_map[tag] for tag in (VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag)
        }
        preflight["baffle_preserved"] = (
            installed_map.get("qwen3:4b-instruct-2507-q4_K_M")
            == "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
        )
        preflight["passed"] = True

        initial_cleanup = cleanup_approved_models(transport)
        rows: list[dict[str, Any]] = []
        consecutive_unexpected_failures = 0

        def check_stop(row: dict[str, Any]) -> None:
            nonlocal consecutive_unexpected_failures
            if row["expected_succeeded"] and not row["inference_succeeded"]:
                consecutive_unexpected_failures += 1
            else:
                consecutive_unexpected_failures = 0
            if consecutive_unexpected_failures >= 2:
                raise RuntimeError("Stopping safely after 2 consecutive unexpected failures")
            if any(r.startswith("partial_cpu_offload:") for r in row["validity_reasons"]):
                raise RuntimeError(f"Stopping safely on CPU spill: {row['validity_reasons']}")

        ex_p1a = OllamaExecutor(p1a_cfg, transport=transport)
        ex_p1b = OllamaExecutor(p1b_cfg, transport=transport)

        with out_jsonl.open("w", encoding="utf-8") as fh:
            # 1. P1-A: Small -> Small (warm reuse)
            for idx, step_id in enumerate(("p1a-reuse-1", "p1a-reuse-2"), start=1):
                row = run_step(
                    suite="1_p1a_reuse",
                    regime="P1-A",
                    executor=ex_p1a,
                    request=make_request(
                        request_id="1b3-s1",
                        step_id=step_id,
                        model=VERIFIED_SMALL_MODEL,
                        nonce=f"s1-{idx}",
                    ),
                    expected_succeeded=True,
                    expected_resident_tags_after={VERIFIED_SMALL_MODEL.tag},
                    fh=fh,
                )
                rows.append(row)
                check_stop(row)

            # 2. P1-A: Small (already resident) -> Large -> Small (eviction & residency)
            r_s2l = run_step(
                suite="2_p1a_switch",
                regime="P1-A",
                executor=ex_p1a,
                request=make_request(
                    request_id="1b3-s2",
                    step_id="p1a-switch-s2l",
                    model=VERIFIED_LARGE_MODEL,
                    nonce="s2-s2l",
                ),
                expected_succeeded=True,
                expected_resident_tags_after={VERIFIED_LARGE_MODEL.tag},
                fh=fh,
            )
            rows.append(r_s2l)
            check_stop(r_s2l)

            r_l2s = run_step(
                suite="2_p1a_switch",
                regime="P1-A",
                executor=ex_p1a,
                request=make_request(
                    request_id="1b3-s2",
                    step_id="p1a-switch-l2s",
                    model=VERIFIED_SMALL_MODEL,
                    nonce="s2-l2s",
                ),
                expected_succeeded=True,
                expected_resident_tags_after={VERIFIED_SMALL_MODEL.tag},
                fh=fh,
            )
            rows.append(r_l2s)
            check_stop(r_l2s)

            between_cleanup = cleanup_approved_models(transport)

            # 3. P1-B: Small -> Large -> Small -> Large (coexistence)
            for idx, (model, expected_after) in enumerate(
                [
                    (VERIFIED_SMALL_MODEL, {VERIFIED_SMALL_MODEL.tag}),
                    (
                        VERIFIED_LARGE_MODEL,
                        {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag},
                    ),
                    (
                        VERIFIED_SMALL_MODEL,
                        {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag},
                    ),
                    (
                        VERIFIED_LARGE_MODEL,
                        {VERIFIED_SMALL_MODEL.tag, VERIFIED_LARGE_MODEL.tag},
                    ),
                ],
                start=1,
            ):
                row = run_step(
                    suite="3_p1b_coexistence",
                    regime="P1-B",
                    executor=ex_p1b,
                    request=make_request(
                        request_id="1b3-s3",
                        step_id=f"p1b-coexist-{idx}",
                        model=model,
                        nonce=f"s3-{idx}",
                    ),
                    expected_succeeded=True,
                    expected_resident_tags_after=expected_after,
                    fh=fh,
                )
                rows.append(row)
                check_stop(row)

            # 4. Reject incorrect digest (both request/config mismatch & installed/tags mismatch)
            #    and invalid context (>2048) before generation.
            bad_req_digest = VERIFIED_SMALL_MODEL.model_copy(update={"digest": "f" * 64})
            rows.append(
                run_step(
                    suite="4_negative_rejections",
                    regime="P1-A",
                    executor=ex_p1a,
                    request=make_request(
                        request_id="1b3-s4",
                        step_id="neg-req-digest",
                        model=bad_req_digest,
                        nonce="s4-1",
                    ),
                    expected_succeeded=False,
                    expected_resident_tags_after=None,
                    fh=fh,
                )
            )

            mismatched_cfg = SwitchboardConfig(
                small_model=bad_req_digest,
                large_model=VERIFIED_LARGE_MODEL,
            )
            ex_tags_mismatch = OllamaExecutor(mismatched_cfg, transport=transport)
            rows.append(
                run_step(
                    suite="4_negative_rejections",
                    regime="P1-A",
                    executor=ex_tags_mismatch,
                    request=make_request(
                        request_id="1b3-s4",
                        step_id="neg-installed-digest",
                        model=bad_req_digest,
                        nonce="s4-2",
                    ),
                    expected_succeeded=False,
                    expected_resident_tags_after=None,
                    fh=fh,
                )
            )

            rows.append(
                run_step(
                    suite="4_negative_rejections",
                    regime="P1-A",
                    executor=ex_p1a,
                    request=make_request(
                        request_id="1b3-s4",
                        step_id="neg-ctx-4096",
                        model=VERIFIED_SMALL_MODEL,
                        num_ctx=4096,
                        nonce="s4-3",
                    ),
                    expected_succeeded=False,
                    expected_resident_tags_after=None,
                    fh=fh,
                )
            )
    finally:
        final_cleanup = cleanup_approved_models(transport)
        ps_end = transport.get_ps()
        transport.close()

    # Check error kinds for negative tests
    neg_rows = [r for r in rows if r["suite"] == "4_negative_rejections"]
    neg_kinds = {
        r["step_id"]: (r["result"]["error"]["kind"] if r["result"].get("error") else None)
        for r in neg_rows
    }
    assert neg_kinds.get("neg-req-digest") == ExecutionErrorKind.RESOURCE_GUARD_ABORT
    assert neg_kinds.get("neg-installed-digest") == ExecutionErrorKind.MODEL_UNAVAILABLE
    assert neg_kinds.get("neg-ctx-4096") == ExecutionErrorKind.RESOURCE_GUARD_ABORT

    summary = {
        "preflight": preflight,
        "initial_cleanup": initial_cleanup,
        "between_cleanup": between_cleanup,
        "final_cleanup": final_cleanup,
        "resident_after_final_cleanup": (
            [m.name for m in ps_end.data.models] if ps_end.ok and ps_end.data else None
        ),
        "total_observations": len(rows),
        "all_experimental_valid": all(r["experimental_valid"] for r in rows),
        "all_cumulative_accounting_ok": all(r["cumulative_accounting_ok"] for r in rows),
        "invalid_observations": [r["step_id"] for r in rows if not r["experimental_valid"]],
        "suite_summary": {
            "p1a_reuse": [
                {
                    "step_id": r["step_id"],
                    "residency_before": r["result"]["residency_before"]["status"],
                    "residency_after": r["result"]["residency_after"]["status"],
                    "load_duration_ms": (
                        round(r["result"]["telemetry"]["load_duration_ns"] / 1e6, 3)
                        if r["result"]["telemetry"]["load_duration_ns"] is not None
                        else None
                    ),
                    "executor_total_wall_ms": round(
                        r["result"]["overhead"]["executor_total_wall_ns"] / 1e6, 3
                    ),
                    "inference_http_ms": round(
                        r["result"]["overhead"]["inference_http_ns"] / 1e6, 3
                    ),
                    "experimental_valid": r["experimental_valid"],
                }
                for r in rows
                if r["suite"] == "1_p1a_reuse"
            ],
            "p1a_switch": [
                {
                    "step_id": r["step_id"],
                    "evicted_tags": r["result"]["overhead"]["evicted_model_tags"],
                    "eviction_ms": round(r["result"]["overhead"]["eviction_ns"] / 1e6, 3),
                    "eviction_verify_ms": round(
                        r["result"]["overhead"]["eviction_verify_ns"] / 1e6, 3
                    ),
                    "load_duration_ms": round(
                        r["result"]["telemetry"]["load_duration_ns"] / 1e6, 3
                    ),
                    "inference_http_ms": round(
                        r["result"]["overhead"]["inference_http_ns"] / 1e6, 3
                    ),
                    "executor_total_wall_ms": round(
                        r["result"]["overhead"]["executor_total_wall_ns"] / 1e6, 3
                    ),
                    "experimental_valid": r["experimental_valid"],
                }
                for r in rows
                if r["suite"] == "2_p1a_switch"
            ],
            "p1b_coexistence": [
                {
                    "step_id": r["step_id"],
                    "model_tag": r["model_tag"],
                    "residency_before": r["result"]["residency_before"]["status"],
                    "resident_after_tags": [
                        m["name"] for m in r["result"]["residency_after"]["resident_models"]
                    ],
                    "eviction_ns": r["result"]["overhead"]["eviction_ns"],
                    "inference_http_ms": round(
                        r["result"]["overhead"]["inference_http_ns"] / 1e6, 3
                    ),
                    "executor_total_wall_ms": round(
                        r["result"]["overhead"]["executor_total_wall_ns"] / 1e6, 3
                    ),
                    "vram_used_mib_after": r["gpu_after"].get("vram_used_mib"),
                    "avail_ram_gib_after": r["ram_after"].get("avail_phys_gib"),
                    "experimental_valid": r["experimental_valid"],
                }
                for r in rows
                if r["suite"] == "3_p1b_coexistence"
            ],
            "negative_rejections": neg_kinds,
        },
        "final_ram": get_ram_snapshot(),
        "final_gpu": get_gpu_snapshot(),
    }
    out_summary.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["all_experimental_valid"] and summary["all_cumulative_accounting_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
