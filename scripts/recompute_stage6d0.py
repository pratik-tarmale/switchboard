"""Independently summarize preserved live development preflight evidence; no inference."""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from bench.eval.evaluator import load_corpus_doc_map, load_ground_truth_map  # noqa: E402
from bench.eval.schema import BenchmarkRunArtifact  # noqa: E402
from bench.protocol.analysis import percentile  # noqa: E402
from bench.protocol.evaluation import evaluate  # noqa: E402
from bench.protocol.journal import read_event_prefix  # noqa: E402
from bench.protocol.manifest import DATASET, rows, sha, verify_freeze  # noqa: E402

BASE = ROOT / "bench/results/stage6d0"


def measure() -> dict[str, Any]:
    verify_freeze()
    plan = rows(BASE / "preflight_plan.jsonl")
    root = BASE / "live_dev"
    records = [json.loads(p.read_text()) for p in sorted((root / "records").glob("*.json"))]
    assert len(records) == len(plan) == 14
    assert {r["cell"]["run_id"] for r in records} == {c["run_id"] for c in plan}
    assert all(r["is_simulated"] is False and r["cell"]["split"] == "dev" for r in records)
    truths = load_ground_truth_map(DATASET, "dev")
    docs = load_corpus_doc_map(DATASET, "dev")
    tasks = {r["task_id"]: r for r in rows(DATASET / "dev/tasks.jsonl")}
    analysis = json.loads((BASE / "independent_analysis.json").read_text())
    samples = json.loads((BASE / "resource_samples.json").read_text())
    good = [s for s in samples if "resources" in s]
    evaluations = {r["run_id"]: r for r in analysis["evaluations"]}
    observations = {r["run_id"]: r for r in analysis["observations"]}
    detail, results, finishes = [], [], []
    residency_max: dict[str, int] = {}
    for r in records:
        c = r["cell"]
        events, torn = read_event_prefix(root / "events" / (c["run_id"] + ".jsonl"))
        assert not torn
        window = [s for s in good if events[0]["utc"] <= s["utc"] <= events[-1]["utc"]]
        calls = [e for e in events if e["event"] == "inference_finished"]
        finishes.extend(calls)
        for event in calls:
            value = event["result"]
            assert value["observed_digest"] == value["expected_digest"]
            for phase in ("residency_before", "residency_after"):
                count = len(value[phase]["resident_models"])
                residency_max[c["regime"]] = max(residency_max.get(c["regime"], 0), count)
                if c["regime"] == "P1-A" and phase == "residency_after":
                    assert count <= 1
        assert len(calls) == sum(e["event"] == "inference_started" for e in events)
        artifact = r.get("artifact")
        verdict = None
        if artifact:
            art = BenchmarkRunArtifact.model_validate_json(json.dumps(artifact))
            ev = evaluate(art, truths[c["task_id"]], docs, tasks[c["task_id"]]["document_ids"])
            assert ev.model_dump(mode="json") == evaluations[c["run_id"]]
            assert ev.task_correct == observations[c["run_id"]]["correct"]
            verdict = (
                "PASS" if ev.task_correct else "UNRESOLVED" if ev.unresolved_semantic else "FAIL"
            )
            results.append(verdict)
        detail.append(
            {
                **c,
                "status": r["status"],
                "strict_verdict": verdict,
                "outcome": artifact["terminal_outcome"] if artifact else None,
                "measured_wall_ms": r.get("measured_latency_ms"),
                "runtime_only_ms": r.get("runtime_only_latency_ms"),
                "calls": len(calls),
                "call_observed_ms": sum(e["executor_observed_ns"] for e in calls) / 1e6,
                "resource_window": "cell_started through last durable per-run event",
                "sample_n": len(window),
                "sampled_min_available_ram_mib": min(
                    (s["resources"]["ram"]["avail_bytes"] / 1024**2 for s in window),
                    default=None,
                ),
                "sampled_peak_used_vram_mib": max(
                    (s["resources"]["vram"]["used_mib"] for s in window), default=None
                ),
                "checkpoint_bytes": sum(
                    p.stat().st_size for p in (root / "checkpoints").glob(c["run_id"] + "*")
                ),
                "portable_bytes": sum(
                    p.stat().st_size for p in (root / "records").glob(c["run_id"] + ".json")
                )
                + sum(p.stat().st_size for p in (root / "events").glob(c["run_id"] + "*")),
            }
        )
    normal = [r for r in detail if r["measured_wall_ms"] is not None]
    exercise = json.loads((BASE / "exercise_summary.json").read_text())
    stats = {
        "wall_ms": [r["measured_wall_ms"] for r in normal],
        "available_ram_mib": [s["resources"]["ram"]["avail_bytes"] / 1024**2 for s in good],
        "used_vram_mib": [s["resources"]["vram"]["used_mib"] for s in good],
        "free_vram_mib": [s["resources"]["vram"]["free_mib"] for s in good],
        "probe_wall_ms": [s["probe_wall_ms"] for s in good],
    }
    distributions = {
        k: {
            "n": len(v),
            "min": min(v),
            "mean": mean(v),
            "p50": percentile(v, 0.5),
            "p95": percentile(v, 0.95),
            "max": max(v),
        }
        for k, v in stats.items()
    }
    with sqlite3.connect(root / "progress.sqlite") as conn:
        progress = dict(conn.execute("SELECT status,COUNT(*) FROM cells GROUP BY status"))
    workflow_ms = sum(r["measured_wall_ms"] for r in normal)
    runtime_ms = sum(r["runtime_only_ms"] for r in normal)
    call_ms = sum(e["executor_observed_ns"] for e in finishes) / 1e6
    logical_bytes = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    per_variant: dict[str, list[float]] = {}
    for r in normal:
        per_variant.setdefault(r["variant"], []).append(r["measured_wall_ms"])
    # Each of 11 variants has 432 full benchmark executions. No imputed latency
    # enters this planning estimate; per-variant sample sizes are only 1 or 2.
    stratified_hours = sum(mean(v) * 432 for v in per_variant.values()) / 3_600_000
    return {
        "freeze_sha256": sha(ROOT / "bench/configs/bench_v1/freeze_manifest.json"),
        "plan_sha256": sha(BASE / "preflight_plan.jsonl"),
        "planned": len(plan),
        "records": len(records),
        "normal_records": len(normal),
        "status_counts": dict(Counter(r["status"] for r in records)),
        "progress_sqlite": progress,
        "strict_normal_verdicts": dict(Counter(results)),
        "independent_evaluation_exact_match": True,
        "distributions": distributions,
        "sample_errors": [s for s in samples if "error" in s],
        "normal_workflow_wall_sum_ms": workflow_ms,
        "normal_runtime_only_sum_ms": runtime_ms,
        "normal_workflow_minus_runtime_ms": workflow_ms - runtime_ms,
        "all_inference_observed_ms_including_interrupted": call_ms,
        "exercise_wall_ms_including_batches_fault_duplicate_probes": exercise["wall_ms"],
        "exercise_minus_normal_workflow_ms": exercise["wall_ms"] - workflow_ms,
        "logical_storage_bytes": logical_bytes,
        "portable_record_event_bytes": sum(r["portable_bytes"] for r in detail),
        "minimum_sampled_disk_free_bytes": min(s["disk_free_bytes"] for s in good),
        "actual_calls": len(finishes),
        "all_observed_model_digests_match": True,
        "maximum_observed_resident_models": residency_max,
        "call_statuses": dict(Counter(e["result"]["status"] for e in finishes)),
        "model_usage": dict(Counter(e["result"]["model_tag"] for e in finishes)),
        "prompt_tokens": sum(e["result"]["telemetry"]["prompt_eval_count"] or 0 for e in finishes),
        "generation_tokens": sum(e["result"]["telemetry"]["eval_count"] or 0 for e in finishes),
        "evictions": sum(
            len((e["result"].get("overhead") or {}).get("evicted_model_tags", [])) for e in finishes
        ),
        "cold_loads": sum(
            e["result"]["residency_before"]["status"] == "not_resident" for e in finishes
        ),
        "routing_ms_normal": sum(
            r.get("runtime_summary", {}).get("total_routing_wall_ms", 0) for r in records
        ),
        "guard_ms_all_calls": sum(
            (e["result"].get("overhead") or {}).get("resource_guard_ns") or 0 for e in finishes
        )
        / 1e6,
        "estimated_full_workflow_hours_equal_variant": stratified_hours,
        "estimated_full_wall_hours_with_observed_exercise_ratio": stratified_hours
        * exercise["wall_ms"]
        / workflow_ms,
        "estimated_full_logical_bytes_linear": logical_bytes * 4752 / len(records),
        "estimated_full_portable_bytes_linear": sum(r["portable_bytes"] for r in detail)
        * 4752
        / len(records),
        "per_variant_normal_wall_ms": per_variant,
        "detail": detail,
        "limits": "Two development tasks; nonrepresentative timing sample; sampled peaks only; "
        "fault/duplicate/probe/startup overhead included in exercise; no hard full-duration bound",
    }


if __name__ == "__main__":
    value = measure()
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / "measurements.json"
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(json.dumps({k: v for k, v in value.items() if k not in ("detail", "distributions")}))
