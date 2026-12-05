"""Bounded Stage 0.1 Ollama GPU hardware profiling harness for Switchboard v3."""

from __future__ import annotations

import argparse
import ctypes
import json
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_SMALL = "qwen2.5:1.5b-instruct-q4_K_M"
DEFAULT_LARGE = "qwen2.5:7b-instruct-q4_K_M"

MIN_SAFE_AVAIL_RAM_BYTES = 1024 * 1024 * 1024  # 1.0 GiB safety floor
MIN_REPRESENTATIVE_EVAL_TOKENS = 32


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


class ResourceSampler:
    """Polls host RAM and GPU VRAM during an inference call to observe sampled peaks."""

    def __init__(self, interval_s: float = 0.2) -> None:
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.samples: list[dict[str, Any]] = []

    def _run(self) -> None:
        while not self._stop.is_set():
            ram = get_ram_snapshot()
            gpu = get_gpu_snapshot()
            self.samples.append(
                {
                    "avail_phys_bytes": ram["avail_phys_bytes"],
                    "vram_used_mib": gpu.get("vram_used_mib"),
                    "gpu_util_pct": gpu.get("gpu_util_pct"),
                }
            )
            self._stop.wait(self.interval_s)

    def __enter__(self) -> ResourceSampler:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def summary(self) -> dict[str, Any]:
        if not self.samples:
            return {"sample_count": 0}
        rams = [
            s["avail_phys_bytes"] for s in self.samples if s.get("avail_phys_bytes") is not None
        ]
        vrams = [s["vram_used_mib"] for s in self.samples if s.get("vram_used_mib") is not None]
        utils = [s["gpu_util_pct"] for s in self.samples if s.get("gpu_util_pct") is not None]
        return {
            "sample_count": len(self.samples),
            "min_avail_ram_bytes": min(rams) if rams else None,
            "min_avail_ram_gib": round(min(rams) / (1024**3), 4) if rams else None,
            "peak_vram_used_mib": max(vrams) if vrams else None,
            "peak_gpu_util_pct": max(utils) if utils else None,
        }


def api_get(path: str, timeout_s: float = 10.0) -> dict[str, Any]:
    with urllib.request.urlopen(f"{OLLAMA_URL}{path}", timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def api_post(
    path: str, payload: dict[str, Any], timeout_s: float = 120.0
) -> tuple[dict[str, Any], float]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{OLLAMA_URL}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
    wall_s = time.perf_counter() - t0
    return parsed, wall_s


def parse_optional_nonneg_int(value: Any) -> int | None:
    """Parse an integer telemetry value >= 0, preserving missing/malformed values as None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            parsed = int(stripped)
        except ValueError:
            return None
        return parsed if parsed >= 0 else None
    return None


def ns_to_ms(duration_ns: int | None) -> float | None:
    """Convert non-negative nanoseconds to milliseconds without coercing None to zero."""
    if duration_ns is None or duration_ns < 0:
        return None
    return round(duration_ns / 1_000_000.0, 2)


def compute_tok_per_s(tokens: int | None, duration_ns: int | None) -> float | None:
    """Compute token throughput (tok/s) from token count and nanosecond duration."""
    if tokens is None or duration_ns is None or tokens < 0 or duration_ns <= 0:
        return None
    return round(tokens / (duration_ns / 1_000_000_000.0), 2)


def classify_residency(
    model: str, resident_before: list[dict[str, Any]] | None
) -> tuple[bool | None, str]:
    """Classify cold/warm/unknown residency strictly from pre-request /api/ps state."""
    if resident_before is None:
        return None, "unknown"
    was_resident = any(m.get("name") == model for m in resident_before)
    return was_resident, ("warm" if was_resident else "cold")


def extract_ollama_telemetry(res: dict[str, Any]) -> dict[str, Any]:
    """Extract Ollama nanosecond timings and token counts while keeping missing fields None."""
    total_ns = parse_optional_nonneg_int(res.get("total_duration"))
    load_ns = parse_optional_nonneg_int(res.get("load_duration"))
    prompt_ns = parse_optional_nonneg_int(res.get("prompt_eval_duration"))
    eval_ns = parse_optional_nonneg_int(res.get("eval_duration"))
    prompt_tok = parse_optional_nonneg_int(res.get("prompt_eval_count"))
    eval_tok = parse_optional_nonneg_int(res.get("eval_count"))

    core_fields = (total_ns, load_ns, prompt_ns, eval_ns, prompt_tok, eval_tok)
    return {
        "total_duration_ns": total_ns,
        "total_duration_ms": ns_to_ms(total_ns),
        "load_duration_ns": load_ns,
        "load_duration_ms": ns_to_ms(load_ns),
        "prompt_eval_count": prompt_tok,
        "prompt_eval_duration_ns": prompt_ns,
        "prompt_eval_duration_ms": ns_to_ms(prompt_ns),
        "prefill_tok_per_s": compute_tok_per_s(prompt_tok, prompt_ns),
        "eval_count": eval_tok,
        "eval_duration_ns": eval_ns,
        "eval_duration_ms": ns_to_ms(eval_ns),
        "decode_tok_per_s": compute_tok_per_s(eval_tok, eval_ns),
        "telemetry_incomplete": any(v is None for v in core_fields),
        "short_generation_warning": (
            eval_tok < MIN_REPRESENTATIVE_EVAL_TOKENS if eval_tok is not None else None
        ),
    }


def parse_ps(ps_payload: dict[str, Any]) -> list[dict[str, Any]]:
    models = []
    raw_models = ps_payload.get("models")
    if not isinstance(raw_models, list):
        return models
    for item in raw_models:
        if not isinstance(item, dict):
            continue
        size = parse_optional_nonneg_int(item.get("size"))
        size_vram = parse_optional_nonneg_int(item.get("size_vram"))
        ratio = (
            round(size_vram / size, 4)
            if size is not None and size_vram is not None and size > 0
            else None
        )
        models.append(
            {
                "name": item.get("name"),
                "digest": item.get("digest"),
                "size_bytes": size,
                "size_vram_bytes": size_vram,
                "gpu_offload_ratio": ratio,
                "context_length": parse_optional_nonneg_int(item.get("context_length")),
                "expires_at": item.get("expires_at"),
                "runner": item.get("runner"),
            }
        )
    return models


def safe_get_ps(timeout_s: float = 10.0) -> list[dict[str, Any]] | None:
    """Query /api/ps safely, returning None when residency state is unavailable."""
    try:
        return parse_ps(api_get("/api/ps", timeout_s=timeout_s))
    except Exception:
        return None


def get_installed_tags() -> dict[str, dict[str, Any]]:
    tags = api_get("/api/tags", timeout_s=10.0)
    return {m["name"]: m for m in tags.get("models", [])}


def unload_model(
    model: str, timeout_s: float = 30.0, settle_delay_s: float = 0.75
) -> dict[str, Any]:
    ps_before = safe_get_ps()
    was_resident, _ = classify_residency(model, ps_before)
    res, wall_s = api_post("/api/generate", {"model": model, "keep_alive": 0}, timeout_s=timeout_s)
    if settle_delay_s > 0:
        time.sleep(settle_delay_s)
    ps_after = safe_get_ps()
    return {
        "model": model,
        "was_resident": was_resident,
        "unload_wall_s": round(wall_s, 4),
        "unload_http_ms": round(wall_s * 1000.0, 2),
        "settle_delay_ms": round(settle_delay_s * 1000.0, 2),
        "done": res.get("done"),
        "resident_after": ps_after,
    }


def unload_all(models: list[str]) -> list[dict[str, Any]]:
    ps_now = parse_ps(api_get("/api/ps"))
    targets = list({m["name"] for m in ps_now if m.get("name")} | set(models))
    results = []
    for m in targets:
        if any(x["name"] == m for x in parse_ps(api_get("/api/ps"))):
            results.append(unload_model(m))
    return results


def build_prompt(target_tokens: int, nonce: str, min_output_words: int = 90) -> str:
    """Build a deterministic non-repeating prompt roughly matching target_tokens."""
    header = (
        f"[BENCH_NONCE={nonce}] Read the numbered policy clauses below and write a clear, "
        f"structured summary of at least {min_output_words} words covering eligibility, "
        "thresholds, and exceptions.\n\n"
    )
    clauses = []
    idx = 1
    # ~1.35 tokens per word + ~35 tokens chat template/overhead; record actual prompt_eval_count.
    approx_words_target = max(15, int((target_tokens - 35) * 0.68))
    word_count = len(header.split())
    while word_count < approx_words_target:
        pct = 65 + (idx % 25)
        days = 5 + (idx % 14)
        fee = 250 + (idx * 35) % 900
        clause = (
            f"Clause {idx:03d}: Students in cohort {idx % 7 + 1} require {pct}% attendance, "
            f"submit medical proof within {days} working days, "
            f"and incur a late administrative fee of INR {fee}."
        )
        clauses.append(clause)
        word_count += len(clause.split())
        idx += 1
    return header + "\n".join(clauses) + "\n\nStructured summary:"


@dataclass
class ProfileConfig:
    small_model: str
    large_model: str
    num_ctx: int
    num_predict: int
    temperature: float
    seed: int
    keep_alive: str
    timeout_s: float
    max_total_s: float


def run_single_inference(
    *,
    phase: str,
    rep: int,
    model: str,
    model_digest: str | None,
    prompt: str,
    target_input_tokens: int | None,
    cfg: ProfileConfig,
    is_warmup: bool = False,
    allow_partial_offload: bool = False,
    extra_fields: dict[str, Any] | None = None,
    jsonl_fh: Any = None,
) -> dict[str, Any]:
    ps_before = safe_get_ps()
    ram_before = get_ram_snapshot()
    gpu_before = get_gpu_snapshot()
    was_resident, residency_cls = classify_residency(model, ps_before)

    if ram_before["avail_phys_bytes"] < MIN_SAFE_AVAIL_RAM_BYTES:
        avail_gib = ram_before["avail_phys_gib"]
        raise RuntimeError(f"Safety abort before {phase}: available RAM {avail_gib} GiB < 1.0 GiB")

    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": cfg.keep_alive,
        "options": {
            "num_ctx": cfg.num_ctx,
            "num_predict": cfg.num_predict,
            "temperature": cfg.temperature,
            "seed": cfg.seed,
        },
    }

    record: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "phase": phase,
        "rep": rep,
        "is_warmup": is_warmup,
        "model": model,
        "expected_digest": model_digest,
        "target_input_tokens": target_input_tokens,
        "options": payload["options"],
        "keep_alive": cfg.keep_alive,
        "resident_before": ps_before,
        "model_was_resident_before": was_resident,
        "residency_classification": residency_cls,
        "ram_before": ram_before,
        "gpu_before": gpu_before,
    }

    try:
        with ResourceSampler(interval_s=0.2) as sampler:
            res, wall_s = api_post("/api/generate", payload, timeout_s=cfg.timeout_s)
        sampled_peak = sampler.summary()
        ps_after = safe_get_ps()
        ram_after = get_ram_snapshot()
        gpu_after = get_gpu_snapshot()

        telemetry = extract_ollama_telemetry(res)

        active_after = (
            next((m for m in ps_after if m.get("name") == model), None)
            if ps_after is not None
            else None
        )
        offload_ratio = active_after.get("gpu_offload_ratio") if active_after else None
        unexpected_cpu_spill = (
            offload_ratio is not None and offload_ratio < 0.999 and not allow_partial_offload
        )

        record.update(
            {
                "ok": True,
                "timed_out": False,
                "error": None,
                "wall_time_s": round(wall_s, 4),
                "wall_time_ms": round(wall_s * 1000.0, 2),
                "done_reason": res.get("done_reason"),
                **telemetry,
                "unexpected_cpu_spill": unexpected_cpu_spill,
                "resident_after": ps_after,
                "ram_after": ram_after,
                "gpu_after": gpu_after,
                "sampled_peak_during_call": sampled_peak,
            }
        )
    except (TimeoutError, urllib.error.URLError, Exception) as exc:
        record.update(
            {
                "ok": False,
                "timed_out": isinstance(exc, TimeoutError) or "timed out" in str(exc).lower(),
                "error": str(exc),
                "resident_after": safe_get_ps(),
                "ram_after": get_ram_snapshot(),
                "gpu_after": get_gpu_snapshot(),
            }
        )

    if extra_fields:
        record.update(extra_fields)

    if jsonl_fh is not None:
        jsonl_fh.write(json.dumps(record) + "\n")
        jsonl_fh.flush()

    return record


def median_or_none(vals: list[float | int | None]) -> float | None:
    clean = [float(v) for v in vals if v is not None]
    return round(statistics.median(clean), 3) if clean else None


def summarize_records(records: list[dict[str, Any]], cfg: ProfileConfig) -> dict[str, Any]:
    ok_recs = [r for r in records if r.get("ok") and not r.get("is_warmup")]
    failures = [r for r in records if not r.get("ok")]

    def model_stats(model: str) -> dict[str, Any]:
        r1 = [r for r in ok_recs if r["model"] == model and r["phase"] == "R1_cold"]
        r2 = [r for r in ok_recs if r["model"] == model and r["phase"].startswith("R2_warm")]
        r2_rep = [r for r in r2 if r.get("short_generation_warning") is False]
        r2_by_len: dict[str, Any] = {}
        for tlen in sorted({r["target_input_tokens"] for r in r2 if r.get("target_input_tokens")}):
            sub = [r for r in r2 if r["target_input_tokens"] == tlen]
            r2_by_len[str(tlen)] = {
                "n": len(sub),
                "actual_prompt_tokens": [r.get("prompt_eval_count") for r in sub],
                "actual_eval_tokens": [r.get("eval_count") for r in sub],
                "median_wall_ms": median_or_none([r.get("wall_time_ms") for r in sub]),
                "median_prefill_tok_per_s": median_or_none(
                    [r.get("prefill_tok_per_s") for r in sub]
                ),
                "median_decode_tok_per_s": median_or_none([r.get("decode_tok_per_s") for r in sub]),
            }
        all_model = r1 + r2
        vram_sizes = [
            m["size_vram_bytes"]
            for r in all_model
            for m in (r.get("resident_after") or [])
            if m.get("name") == model and m.get("size_vram_bytes") is not None
        ]
        sampled_peaks = [
            r["sampled_peak_during_call"].get("peak_vram_used_mib")
            for r in all_model
            if r.get("sampled_peak_during_call")
        ]
        min_rams = [
            r["sampled_peak_during_call"].get("min_avail_ram_gib")
            for r in all_model
            if r.get("sampled_peak_during_call")
        ]
        return {
            "r1_cold_n": len(r1),
            "r1_median_wall_ms": median_or_none([r.get("wall_time_ms") for r in r1]),
            "r1_median_load_ms": median_or_none([r.get("load_duration_ms") for r in r1]),
            "r1_median_decode_tok_per_s": median_or_none([r.get("decode_tok_per_s") for r in r1]),
            "r2_warm_n": len(r2),
            "r2_representative_n": len(r2_rep),
            "r2_median_wall_ms": median_or_none([r.get("wall_time_ms") for r in r2]),
            "r2_median_load_ms": median_or_none([r.get("load_duration_ms") for r in r2]),
            "r2_median_prefill_tok_per_s": median_or_none([r.get("prefill_tok_per_s") for r in r2]),
            "r2_median_decode_tok_per_s": median_or_none(
                [r.get("decode_tok_per_s") for r in r2_rep]
            ),
            "r2_by_prompt_length": r2_by_len,
            "ps_size_vram_bytes": max(vram_sizes) if vram_sizes else None,
            "sampled_peak_vram_used_mib": max(sampled_peaks) if sampled_peaks else None,
            "sampled_min_avail_ram_gib": min(min_rams) if min_rams else None,
        }

    r3_s2l = [r for r in ok_recs if r["phase"] == "R3_switch_s2l"]
    r3_l2s = [r for r in ok_recs if r["phase"] == "R3_switch_l2s"]
    r4 = [r for r in records if r["phase"].startswith("R4_coexist")]

    def _unload_http_ms(rec: dict[str, Any]) -> float | None:
        if rec.get("unload_http_ms") is not None:
            return float(rec["unload_http_ms"])
        uc = rec.get("unload_check") or {}
        if uc.get("unload_http_ms") is not None:
            return float(uc["unload_http_ms"])
        if uc.get("unload_wall_s") is not None:
            return round(float(uc["unload_wall_s"]) * 1000.0, 2)
        return None

    def _settle_ms(rec: dict[str, Any]) -> float | None:
        if rec.get("settle_delay_ms") is not None:
            return float(rec["settle_delay_ms"])
        uc = rec.get("unload_check") or {}
        if uc.get("settle_delay_ms") is not None:
            return float(uc["settle_delay_ms"])
        return None

    return {
        "config": cfg.__dict__,
        "total_records": len(records),
        "failure_count": len(failures),
        "models": {
            cfg.small_model: model_stats(cfg.small_model),
            cfg.large_model: model_stats(cfg.large_model),
        },
        "r3_switching": {
            "small_to_large_n": len(r3_s2l),
            "small_to_large_median_wall_ms": median_or_none(
                [r.get("wall_time_ms") for r in r3_s2l]
            ),
            "small_to_large_median_load_ms": median_or_none(
                [r.get("load_duration_ms") for r in r3_s2l]
            ),
            "small_to_large_median_unload_http_ms": median_or_none(
                [_unload_http_ms(r) for r in r3_s2l]
            ),
            "small_to_large_median_settle_delay_ms": median_or_none(
                [_settle_ms(r) for r in r3_s2l]
            ),
            "large_to_small_n": len(r3_l2s),
            "large_to_small_median_wall_ms": median_or_none(
                [r.get("wall_time_ms") for r in r3_l2s]
            ),
            "large_to_small_median_load_ms": median_or_none(
                [r.get("load_duration_ms") for r in r3_l2s]
            ),
            "large_to_small_median_unload_http_ms": median_or_none(
                [_unload_http_ms(r) for r in r3_l2s]
            ),
            "large_to_small_median_settle_delay_ms": median_or_none(
                [_settle_ms(r) for r in r3_l2s]
            ),
        },
        "r4_coexistence": [
            {
                "phase": r["phase"],
                "model": r["model"],
                "ok": r.get("ok"),
                "wall_time_ms": r.get("wall_time_ms"),
                "load_duration_ms": r.get("load_duration_ms"),
                "resident_before": r.get("resident_before"),
                "resident_after": r.get("resident_after"),
                "ram_after_gib": r.get("ram_after", {}).get("avail_phys_gib"),
                "vram_after_mib": r.get("gpu_after", {}).get("vram_used_mib"),
                "error": r.get("error"),
            }
            for r in r4
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Switchboard v3 Stage 0.1 GPU hardware profiler")
    parser.add_argument("--mode", choices=["smoke", "matrix"], required=True)
    parser.add_argument("--small", default=DEFAULT_SMALL)
    parser.add_argument("--large", default=DEFAULT_LARGE)
    parser.add_argument("--num-ctx", type=int, default=2048)
    parser.add_argument("--num-predict", type=int, default=160)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--max-total-s", type=float, default=900.0)
    parser.add_argument("--out", default="bench/results/stage0_profile.jsonl")
    parser.add_argument("--summary-out", default="bench/results/stage0_summary.json")
    args = parser.parse_args()

    cfg = ProfileConfig(
        small_model=args.small,
        large_model=args.large,
        num_ctx=args.num_ctx,
        num_predict=args.num_predict if args.mode == "matrix" else 48,
        temperature=0.0,
        seed=42,
        keep_alive="5m",
        timeout_s=args.timeout,
        max_total_s=args.max_total_s,
    )

    tags = get_installed_tags()
    for m in (cfg.small_model, cfg.large_model):
        if m not in tags:
            print(f"ERROR: Required model '{m}' is not installed in Ollama.", file=sys.stderr)
            return 2

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path = Path(args.summary_out)
    summary_path.parent.mkdir(parents=True, exist_ok=True)

    t_start = time.monotonic()
    records: list[dict[str, Any]] = []
    consecutive_failures = 0

    def check_guardrails(rec: dict[str, Any]) -> None:
        nonlocal consecutive_failures
        if not rec.get("ok"):
            consecutive_failures += 1
        else:
            consecutive_failures = 0
        if consecutive_failures >= 2:
            raise RuntimeError("Stopping: 2 consecutive inference failures.")
        if rec.get("unexpected_cpu_spill"):
            raise RuntimeError(
                f"Stopping: unexpected partial CPU offload on {rec['model']}: "
                f"{rec['resident_after']}"
            )
        if time.monotonic() - t_start > cfg.max_total_s:
            raise RuntimeError(f"Stopping: exceeded max_total_s={cfg.max_total_s}s.")

    unload_all([cfg.small_model, cfg.large_model])
    mode_mode = "w" if args.mode == "matrix" else "w"
    with out_path.open(mode_mode, encoding="utf-8") as fh:
        try:
            if args.mode == "smoke":
                for model in (cfg.small_model, cfg.large_model):
                    unload_all([cfg.small_model, cfg.large_model])
                    prompt = build_prompt(64, nonce=f"smoke-{model}", min_output_words=20)
                    rec = run_single_inference(
                        phase="smoke",
                        rep=1,
                        model=model,
                        model_digest=tags[model]["digest"],
                        prompt=prompt,
                        target_input_tokens=64,
                        cfg=cfg,
                        jsonl_fh=fh,
                    )
                    records.append(rec)
                    check_guardrails(rec)
                unload_all([cfg.small_model, cfg.large_model])
            else:
                # R1: 3 cold-load repetitions per model
                for model in (cfg.small_model, cfg.large_model):
                    for rep in range(1, 4):
                        unload_all([cfg.small_model, cfg.large_model])
                        time.sleep(0.75)
                        prompt = build_prompt(128, nonce=f"r1-{model}-{rep}", min_output_words=85)
                        rec = run_single_inference(
                            phase="R1_cold",
                            rep=rep,
                            model=model,
                            model_digest=tags[model]["digest"],
                            prompt=prompt,
                            target_input_tokens=128,
                            cfg=cfg,
                            jsonl_fh=fh,
                        )
                        records.append(rec)
                        check_guardrails(rec)

                # R2: 1 warmup + 3 measured warm requests per model at ~128/512/1536 input tokens
                for model in (cfg.small_model, cfg.large_model):
                    unload_all([cfg.small_model, cfg.large_model])
                    warm_prompt = build_prompt(128, nonce=f"r2-warmup-{model}", min_output_words=85)
                    wrec = run_single_inference(
                        phase="R2_warmup",
                        rep=0,
                        model=model,
                        model_digest=tags[model]["digest"],
                        prompt=warm_prompt,
                        target_input_tokens=128,
                        cfg=cfg,
                        is_warmup=True,
                        jsonl_fh=fh,
                    )
                    records.append(wrec)
                    check_guardrails(wrec)

                    for tlen in (128, 512, 1536):
                        for rep in range(1, 4):
                            prompt = build_prompt(
                                tlen, nonce=f"r2-{model}-{tlen}-{rep}", min_output_words=85
                            )
                            rec = run_single_inference(
                                phase=f"R2_warm_{tlen}",
                                rep=rep,
                                model=model,
                                model_digest=tags[model]["digest"],
                                prompt=prompt,
                                target_input_tokens=tlen,
                                cfg=cfg,
                                jsonl_fh=fh,
                            )
                            records.append(rec)
                            check_guardrails(rec)

                # R3: 3 small -> large -> small cycles under controlled single-model residency
                for cycle in range(1, 4):
                    unload_all([cfg.small_model, cfg.large_model])
                    p_seed = build_prompt(128, nonce=f"r3-seed-{cycle}", min_output_words=85)
                    r_seed = run_single_inference(
                        phase="R3_seed_small",
                        rep=cycle,
                        model=cfg.small_model,
                        model_digest=tags[cfg.small_model]["digest"],
                        prompt=p_seed,
                        target_input_tokens=128,
                        cfg=cfg,
                        is_warmup=True,
                        jsonl_fh=fh,
                    )
                    records.append(r_seed)
                    check_guardrails(r_seed)

                    # Request-scoped explicit unload before loading large (single-model residency)
                    t_ev0 = time.perf_counter()
                    u1 = unload_model(cfg.small_model)
                    evict_s2l_ms = round((time.perf_counter() - t_ev0) * 1000.0, 2)
                    p_large = build_prompt(128, nonce=f"r3-s2l-{cycle}", min_output_words=85)
                    r_s2l = run_single_inference(
                        phase="R3_switch_s2l",
                        rep=cycle,
                        model=cfg.large_model,
                        model_digest=tags[cfg.large_model]["digest"],
                        prompt=p_large,
                        target_input_tokens=128,
                        cfg=cfg,
                        extra_fields={
                            "explicit_unload_prev_ms": evict_s2l_ms,
                            "unload_http_ms": u1["unload_http_ms"],
                            "settle_delay_ms": u1["settle_delay_ms"],
                            "unload_check": u1,
                        },
                        jsonl_fh=fh,
                    )
                    records.append(r_s2l)
                    check_guardrails(r_s2l)

                    # Request-scoped explicit unload before loading small
                    t_ev1 = time.perf_counter()
                    u2 = unload_model(cfg.large_model)
                    evict_l2s_ms = round((time.perf_counter() - t_ev1) * 1000.0, 2)
                    p_small = build_prompt(128, nonce=f"r3-l2s-{cycle}", min_output_words=85)
                    r_l2s = run_single_inference(
                        phase="R3_switch_l2s",
                        rep=cycle,
                        model=cfg.small_model,
                        model_digest=tags[cfg.small_model]["digest"],
                        prompt=p_small,
                        target_input_tokens=128,
                        cfg=cfg,
                        extra_fields={
                            "explicit_unload_prev_ms": evict_l2s_ms,
                            "unload_http_ms": u2["unload_http_ms"],
                            "settle_delay_ms": u2["settle_delay_ms"],
                            "unload_check": u2,
                        },
                        jsonl_fh=fh,
                    )
                    records.append(r_l2s)
                    check_guardrails(r_l2s)

                # R4: Coexistence probe (do NOT unload small first; observe eviction/residency)
                unload_all([cfg.small_model, cfg.large_model])
                r4_small = run_single_inference(
                    phase="R4_coexist_step1_small",
                    rep=1,
                    model=cfg.small_model,
                    model_digest=tags[cfg.small_model]["digest"],
                    prompt=build_prompt(128, nonce="r4-small", min_output_words=85),
                    target_input_tokens=128,
                    cfg=cfg,
                    allow_partial_offload=True,
                    jsonl_fh=fh,
                )
                records.append(r4_small)
                r4_large = run_single_inference(
                    phase="R4_coexist_step2_large_without_unload",
                    rep=1,
                    model=cfg.large_model,
                    model_digest=tags[cfg.large_model]["digest"],
                    prompt=build_prompt(128, nonce="r4-large", min_output_words=85),
                    target_input_tokens=128,
                    cfg=cfg,
                    allow_partial_offload=True,
                    jsonl_fh=fh,
                )
                records.append(r4_large)
        finally:
            unload_all([cfg.small_model, cfg.large_model])

    summary = summarize_records(records, cfg)
    summary["elapsed_total_s"] = round(time.monotonic() - t_start, 2)
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0 if summary["failure_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
