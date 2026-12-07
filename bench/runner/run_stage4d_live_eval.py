"""Stage 4D bounded live E/E-noesc/F development validation under P1-A and P1-B."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.runner.run_stage3c_live_eval import (  # noqa: E402
    _check_post_run_correctness,
    _unload_approved_models,
)

from switchboard.config import (  # noqa: E402
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import RoutingStrategyId  # noqa: E402
from switchboard.executors import OllamaExecutor, build_dev_corpus  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
)
from switchboard.executors.retrieval import DeterministicBM25Retriever  # noqa: E402
from switchboard.planner import WorkflowKind  # noqa: E402
from switchboard.resource_guard import (  # noqa: E402
    NvidiaSmiVramProvider,
    ResourceGuard,
    Win32HostRamProvider,
)
from switchboard.router import (  # noqa: E402
    AdaptiveCostModel,
    build_router,
    load_quality_calibrations,
    stage0_p1_timings,
)
from switchboard.runtime.pipeline import SwitchboardWorkflowRunner, summarize_workflow_run  # noqa: E402


def _extract_predicted_latency(summary: dict[str, Any]) -> tuple[float | None, float | None]:
    """Sum step-level or extract request-level predicted expected & budget latency (ms)."""
    sels = summary.get("cost_selections") or []
    if not sels:
        return None, None
    strategy = summary.get("routing_strategy")
    if strategy == "F":
        first = sels[0]
        sel_tier = first.get("selected_tier")
        if sel_tier is None:
            return None, None
        est = next((e for e in first["estimates"] if e["tier"] == sel_tier), None)
        if est is None:
            return None, None
        return est.get("expected_latency_ms"), est.get("budget_latency_ms")

    exp_total = 0.0
    bud_total = 0.0
    counted = 0
    for sel in sels:
        sel_tier = sel.get("selected_tier")
        if sel_tier is None:
            continue
        est = next((e for e in sel["estimates"] if e["tier"] == sel_tier), None)
        if est is None or est.get("expected_latency_ms") is None:
            continue
        exp_total += float(est["expected_latency_ms"])
        bud_total += float(est["budget_latency_ms"] or 0.0)
        counted += 1
    return (round(exp_total, 3), round(bud_total, 3)) if counted > 0 else (None, None)


def compute_stage4d_aggregates(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Independently recompute per-(regime, strategy_variant) aggregates from raw JSONL records."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rec in records:
        key = (str(rec["regime"]), str(rec["strategy_label"]))
        grouped.setdefault(key, []).append(rec)

    out: dict[str, dict[str, Any]] = {}
    for (regime, label_str), group in sorted(grouped.items()):
        key_str = f"{regime}:{label_str}"
        latencies = sorted(float(r["total_wall_ms"]) for r in group)
        p50 = (
            latencies[len(latencies) // 2]
            if len(latencies) % 2 == 1
            else ((latencies[len(latencies) // 2 - 1] + latencies[len(latencies) // 2]) / 2.0)
        )
        preds = [
            float(r["predicted_expected_ms"])
            for r in group
            if r["predicted_expected_ms"] is not None
        ]
        pred_errors = [
            float(r["total_wall_ms"]) - float(r["predicted_expected_ms"])
            for r in group
            if r["predicted_expected_ms"] is not None
        ]
        small_calls = sum(
            1 for r in group for dec in r["routing_decisions"] if dec["selected_tier"] == "small"
        )
        large_calls = sum(
            1 for r in group for dec in r["routing_decisions"] if dec["selected_tier"] == "large"
        )
        out[key_str] = {
            "regime": regime,
            "strategy_label": label_str,
            "total_runs": len(group),
            "answer_count": sum(1 for r in group if r["terminal_outcome"] == "ANSWER"),
            "abstain_count": sum(1 for r in group if r["terminal_outcome"] == "ABSTAIN"),
            "failed_count": sum(1 for r in group if r["terminal_outcome"] == "FAILED"),
            "correct_count": sum(1 for r in group if r["task_correct"]),
            "mean_wall_ms": round(sum(latencies) / len(latencies), 3),
            "p50_wall_ms": round(p50, 3),
            "max_wall_ms": round(max(latencies), 3),
            "mean_predicted_expected_ms": (round(sum(preds) / len(preds), 3) if preds else None),
            "mean_prediction_error_ms": (
                round(sum(pred_errors) / len(pred_errors), 3) if pred_errors else None
            ),
            "total_prompt_tokens": sum(int(r["total_prompt_eval_tokens"]) for r in group),
            "total_eval_tokens": sum(int(r["total_eval_tokens"]) for r in group),
            "total_escalations": sum(int(r["total_escalations"]) for r in group),
            "total_attempts": sum(int(r["total_attempts"]) for r in group),
            "total_evictions": sum(int(r["eviction_count"]) for r in group),
            "total_cold_loads": sum(int(r["cold_load_count"]) for r in group),
            "total_routing_wall_ms": round(
                sum(float(r["total_routing_wall_ms"]) for r in group), 3
            ),
            "total_resource_guard_ms": round(
                sum(float(r["total_resource_guard_ms"]) for r in group), 3
            ),
            "total_eviction_ms": round(sum(float(r["total_eviction_ms"]) for r in group), 3),
            "small_llm_calls": small_calls,
            "large_llm_calls": large_calls,
            "routing_diversity_present": small_calls > 0 and large_calls > 0,
        }
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage 4D bounded live E/F development eval.")
    parser.add_argument("--calibration-json", required=True)
    args = parser.parse_args(argv)

    raw_cal_path = Path(args.calibration_json)
    cal_path = raw_cal_path if raw_cal_path.is_absolute() else (_REPO_ROOT / raw_cal_path).resolve()
    calibrations = load_quality_calibrations(cal_path)
    cost_model = AdaptiveCostModel(timings=stage0_p1_timings(), quality=calibrations)

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = results_dir / f"stage4d_ef_live_{run_ts}.jsonl"
    summary_path = results_dir / f"stage4d_ef_summary_{run_ts}.json"

    p1a_cfg = build_p1a_single_residency_config()
    p1b_cfg = build_p1b_simultaneous_residency_config()
    approved_tags = (p1a_cfg.small_model.tag, p1a_cfg.large_model.tag)

    guard = ResourceGuard.create_default()
    ram_before = Win32HostRamProvider().read_ram()
    vram_before = NvidiaSmiVramProvider().read_vram()
    admin = OllamaHttpTransport(OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url))

    corpus = build_dev_corpus()
    retriever = DeterministicBM25Retriever(corpus)
    tasks: tuple[dict[str, Any], ...] = (
        {
            "task_key": "w1_attendance",
            "workflow": WorkflowKind.W1,
            "query": "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "expected_amount": "55.00",
        },
        {
            "task_key": "w1_tuition_refund",
            "workflow": WorkflowKind.W1,
            "query": (
                "Compute Week 1 withdrawal 90 percent tuition refund on 2000.00 USD tuition paid."
            ),
            "expected_amount": "1750.00",
        },
        {
            "task_key": "w2_library",
            "workflow": WorkflowKind.W2,
            "query": (
                "How many general circulation volumes can undergraduate students borrow "
                "and for how many calendar days?"
            ),
            "expected_numbers": ("6", "14"),
        },
        {
            "task_key": "w2_compute_lab",
            "workflow": WorkflowKind.W2,
            "query": (
                "For how many hour blocks may GPU workstations be reserved and when are "
                "idle sessions reclaimed?"
            ),
            "expected_numbers": ("4", "30"),
        },
    )

    strategy_variants: tuple[tuple[str, RoutingStrategyId, int | None], ...] = (
        ("E", RoutingStrategyId.E, None),
        ("E_noesc", RoutingStrategyId.E, 0),
        ("F", RoutingStrategyId.F, None),
    )

    records: list[dict[str, Any]] = []
    block_cleanups: list[dict[str, Any]] = []

    try:
        tags_res = admin.get_tags()
        if not tags_res.ok or tags_res.data is None:
            raise RuntimeError("Preflight /api/tags failed")
        installed = {m.name: m.digest for m in tags_res.data.models}
        for m in (p1a_cfg.small_model, p1a_cfg.large_model):
            if installed.get(m.tag) != m.digest:
                raise RuntimeError(f"Digest mismatch for {m.tag}")

        initial_cleanup = _unload_approved_models(admin, approved_tags)

        for regime_name, cfg in (("P1-A", p1a_cfg), ("P1-B", p1b_cfg)):
            executor = OllamaExecutor(config=cfg, resource_guard=guard)
            try:
                for label_str, strat_id, max_esc in strategy_variants:
                    cleanup = _unload_approved_models(admin, approved_tags)
                    cleanup["block"] = f"{regime_name}:{label_str}"
                    block_cleanups.append(cleanup)

                    router = build_router(
                        strat_id,
                        cost_model=cost_model,
                        max_escalations=max_esc,
                    )
                    runners = {
                        WorkflowKind.W1: SwitchboardWorkflowRunner(
                            workflow_kind=WorkflowKind.W1,
                            config=cfg,
                            llm_executor=executor,
                            retriever=retriever,
                            top_k=2,
                            response_format="json",
                            router=router,
                        ),
                        WorkflowKind.W2: SwitchboardWorkflowRunner(
                            workflow_kind=WorkflowKind.W2,
                            config=cfg,
                            llm_executor=executor,
                            retriever=retriever,
                            top_k=2,
                            response_format="json",
                            router=router,
                        ),
                    }

                    for t_idx, task in enumerate(tasks, start=1):
                        run_id = (
                            f"s4d-{regime_name.lower().replace('-', '')}-"
                            f"{label_str.lower()}-{t_idx}-{run_ts}"
                        )
                        state = runners[task["workflow"]].run(
                            run_id=run_id,
                            query=task["query"],
                            routing_strategy=strat_id,
                            max_escalations=max_esc,
                        )
                        summary = summarize_workflow_run(
                            state,
                            config=cfg,
                            expected_amount=task.get("expected_amount"),
                        )
                        task_correct, check_detail = _check_post_run_correctness(task, summary)
                        pred_exp, pred_bud = _extract_predicted_latency(summary)
                        summary["regime"] = regime_name
                        summary["strategy_label"] = label_str
                        summary["task_key"] = task["task_key"]
                        summary["task_correct"] = task_correct
                        summary["correctness_detail"] = check_detail
                        summary["predicted_expected_ms"] = pred_exp
                        summary["predicted_budget_ms"] = pred_bud
                        records.append(summary)
                        print(
                            f"[{regime_name}][{label_str}] {task['task_key']}: "
                            f"{summary['terminal_outcome']} correct={task_correct} "
                            f"wall={summary['total_wall_ms']}ms pred={pred_exp}ms "
                            f"tiers={[d['selected_tier'] for d in summary['routing_decisions']]}"
                        )
            finally:
                executor.close()

        final_cleanup = _unload_approved_models(admin, approved_tags)
    finally:
        admin.close()

    ram_after = Win32HostRamProvider().read_ram()
    vram_after = NvidiaSmiVramProvider().read_vram()

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    raw_rows = [
        json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line
    ]
    recomputed = compute_stage4d_aggregates(raw_rows)
    if len(raw_rows) != len(records):
        raise RuntimeError("JSONL verification line count mismatch")

    payload = {
        "run_timestamp_utc": run_ts,
        "evidence_status": "development_matched_ef_validation_not_final_benchmark",
        "calibration_artifact": str(cal_path.relative_to(_REPO_ROOT).as_posix()),
        "corpus_id": corpus.corpus_id,
        "corpus_hash": corpus.corpus_hash,
        "preflight_resources": {
            "host_ram": ram_before.model_dump(mode="json"),
            "gpu_vram": vram_before.model_dump(mode="json"),
            "initial_cleanup": initial_cleanup,
        },
        "postflight_resources": {
            "host_ram": ram_after.model_dump(mode="json"),
            "gpu_vram": vram_after.model_dump(mode="json"),
            "final_cleanup": final_cleanup,
        },
        "block_cleanups": block_cleanups,
        "total_runs": len(raw_rows),
        "by_regime_strategy": recomputed,
        "runs": raw_rows,
    }
    summary_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"WROTE {jsonl_path}")
    print(f"WROTE {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
