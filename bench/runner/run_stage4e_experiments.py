"""Stage 4E matched live development validation comparing B, E, E_noesc, and F across policies."""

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
from bench.runner.run_stage4d_live_eval import _extract_predicted_latency  # noqa: E402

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
    CostPolicy,
    RecoveryPolicyMode,
    build_router,
    load_quality_calibrations,
    stage0_p1_timings,
)
from switchboard.runtime.pipeline import SwitchboardWorkflowRunner, summarize_workflow_run  # noqa: E402


def compute_stage4e_aggregates(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Independently recompute per-(policy_label, regime, strategy_label) metrics from JSONL."""
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for rec in records:
        key = (str(rec["policy_label"]), str(rec["regime"]), str(rec["strategy_label"]))
        grouped.setdefault(key, []).append(rec)

    out: dict[str, dict[str, Any]] = {}
    for (policy_label, regime, label_str), group in sorted(grouped.items()):
        key_str = f"{policy_label}:{regime}:{label_str}"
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
        fallback_decisions = sum(
            1
            for r in group
            for dec in r["routing_decisions"]
            if "recovery_fallback" in str(dec.get("rule_id", ""))
        )
        out[key_str] = {
            "policy_label": policy_label,
            "regime": regime,
            "strategy_label": label_str,
            "total_runs": len(group),
            "answer_count": sum(1 for r in group if r["terminal_outcome"] == "ANSWER"),
            "abstain_count": sum(1 for r in group if r["terminal_outcome"] == "ABSTAIN"),
            "failed_count": sum(1 for r in group if r["terminal_outcome"] == "FAILED"),
            "correct_count": sum(1 for r in group if r["task_correct"]),
            "coverage": round(
                sum(1 for r in group if r["terminal_outcome"] == "ANSWER") / len(group), 4
            ),
            "accuracy": round(sum(1 for r in group if r["task_correct"]) / len(group), 4),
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
            "fallback_decisions": fallback_decisions,
            "routing_diversity_present": small_calls > 0 and large_calls > 0,
        }
    return out


def _matched_dev_tasks() -> tuple[dict[str, Any], ...]:
    return (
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stage 4E matched live E/F recovery validation under P1-A and P1-B."
    )
    parser.add_argument("--calibration-json", required=True)
    parser.add_argument(
        "--summarize-jsonl",
        default=None,
        help="Optional existing stage4e_live_runs JSONL file to summarize without re-running.",
    )
    args = parser.parse_args(argv)

    raw_cal_path = Path(args.calibration_json)
    cal_path = raw_cal_path if raw_cal_path.is_absolute() else (_REPO_ROOT / raw_cal_path).resolve()

    if args.summarize_jsonl is not None:
        jsonl_arg = Path(args.summarize_jsonl)
        jsonl_path = jsonl_arg if jsonl_arg.is_absolute() else (_REPO_ROOT / jsonl_arg).resolve()
        rows = [
            json.loads(line)
            for line in jsonl_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        recomputed = compute_stage4e_aggregates(rows)
        ram_now = Win32HostRamProvider().read_ram()
        vram_now = NvidiaSmiVramProvider().read_vram()
        p1a_cfg = build_p1a_single_residency_config()
        admin = OllamaHttpTransport(OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url))
        try:
            final_cleanup = _unload_approved_models(
                admin, (p1a_cfg.small_model.tag, p1a_cfg.large_model.tag)
            )
        finally:
            admin.close()
        ts_suffix = jsonl_path.stem.removeprefix("stage4e_live_runs_")
        summary_path = jsonl_path.parent / f"stage4e_live_summary_{ts_suffix}.json"
        summary_payload = {
            "stage": "4E",
            "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "calibration_artifact": str(cal_path.relative_to(_REPO_ROOT)).replace("\\", "/"),
            "raw_runs_jsonl": str(jsonl_path.relative_to(_REPO_ROOT)).replace("\\", "/"),
            "total_runs": len(rows),
            "postflight_resources": {
                "host_ram": ram_now.model_dump(mode="json"),
                "gpu_vram": vram_now.model_dump(mode="json"),
                "final_cleanup": final_cleanup,
            },
            "post_run_approved_residents": final_cleanup.get("after_approved_models", []),
            "strict_comparator_reference": "bench/results/stage4d_ef_summary_20261207T091716Z.json",
            "aggregates": recomputed,
        }
        summary_path.write_text(
            json.dumps(summary_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        print(f"Summarized {len(rows)} runs -> {summary_path}")
        return 0

    calibrations = load_quality_calibrations(cal_path)

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = results_dir / f"stage4e_live_runs_{run_ts}.jsonl"
    summary_path = results_dir / f"stage4e_live_summary_{run_ts}.json"

    p1a_cfg = build_p1a_single_residency_config()
    p1b_cfg = build_p1b_simultaneous_residency_config()
    approved_tags = (p1a_cfg.small_model.tag, p1a_cfg.large_model.tag)

    guard = ResourceGuard.create_default()
    ram_before = Win32HostRamProvider().read_ram()
    vram_before = NvidiaSmiVramProvider().read_vram()
    admin = OllamaHttpTransport(OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url))

    retriever = DeterministicBM25Retriever(build_dev_corpus())
    tasks = _matched_dev_tasks()

    experiment_blocks: tuple[
        tuple[str, CostPolicy | None, tuple[tuple[str, RoutingStrategyId, int | None], ...]],
        ...,
    ] = (
        ("fixed_large_baseline", None, (("B", RoutingStrategyId.B, None),)),
        (
            "strict_or_large_fallback",
            CostPolicy(recovery_mode=RecoveryPolicyMode.STRICT_OR_LARGE_FALLBACK),
            (
                ("E", RoutingStrategyId.E, None),
                ("E_noesc", RoutingStrategyId.E, 0),
                ("F", RoutingStrategyId.F, None),
            ),
        ),
        (
            "beta_or_large_fallback_z0",
            CostPolicy(
                recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
                beta_penalty_z=0.0,
            ),
            (
                ("E", RoutingStrategyId.E, None),
                ("E_noesc", RoutingStrategyId.E, 0),
                ("F", RoutingStrategyId.F, None),
            ),
        ),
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

        for policy_label, policy, variants in experiment_blocks:
            cost_model = (
                AdaptiveCostModel(
                    timings=stage0_p1_timings(),
                    quality=calibrations,
                    policy=policy,
                )
                if policy is not None
                else None
            )
            for regime_name, cfg in (("P1-A", p1a_cfg), ("P1-B", p1b_cfg)):
                executor = OllamaExecutor(config=cfg, resource_guard=guard)
                try:
                    for label_str, strat_id, max_esc in variants:
                        cleanup = _unload_approved_models(admin, approved_tags)
                        cleanup["block"] = f"{policy_label}:{regime_name}:{label_str}"
                        block_cleanups.append(cleanup)

                        router = (
                            build_router(
                                strat_id,
                                cost_model=cost_model,
                                max_escalations=max_esc,
                            )
                            if cost_model is not None
                            else build_router(strat_id)
                        )
                        runners = {
                            wf: SwitchboardWorkflowRunner(
                                workflow_kind=wf,
                                config=cfg,
                                llm_executor=executor,
                                retriever=retriever,
                                top_k=2,
                                response_format="json",
                                router=router,
                            )
                            for wf in (WorkflowKind.W1, WorkflowKind.W2)
                        }

                        for t_idx, task in enumerate(tasks, start=1):
                            run_id = (
                                f"s4e-{policy_label[:6]}-{regime_name.lower().replace('-', '')}-"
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
                            summary["policy_label"] = policy_label
                            summary["regime"] = regime_name
                            summary["strategy_label"] = label_str
                            summary["task_key"] = task["task_key"]
                            summary["task_correct"] = task_correct
                            summary["correctness_detail"] = check_detail
                            summary["predicted_expected_ms"] = pred_exp
                            summary["predicted_budget_ms"] = pred_bud
                            records.append(summary)
                            tiers = [d["selected_tier"] for d in summary["routing_decisions"]]
                            print(
                                f"[{policy_label}][{regime_name}][{label_str}] "
                                f"{task['task_key']}: {summary['terminal_outcome']} "
                                f"correct={task_correct} wall={summary['total_wall_ms']}ms "
                                f"tiers={tiers}",
                                flush=True,
                            )
                finally:
                    executor.close()

        final_cleanup = _unload_approved_models(admin, approved_tags)
    finally:
        admin.close()

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    recomputed = compute_stage4e_aggregates(
        [
            json.loads(line)
            for line in jsonl_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    )
    ram_after = Win32HostRamProvider().read_ram()
    vram_after = NvidiaSmiVramProvider().read_vram()

    summary_payload = {
        "stage": "4E",
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "calibration_artifact": str(cal_path.relative_to(_REPO_ROOT)).replace("\\", "/"),
        "raw_runs_jsonl": str(jsonl_path.relative_to(_REPO_ROOT)).replace("\\", "/"),
        "total_runs": len(records),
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
        "post_run_approved_residents": final_cleanup.get("after_approved_models", []),
        "strict_comparator_reference": "bench/results/stage4d_ef_summary_20261207T091716Z.json",
        "aggregates": recomputed,
    }
    summary_path.write_text(
        json.dumps(summary_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"\nSaved {len(records)} runs -> {jsonl_path}")
    print(f"Saved summary -> {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
