"""Bounded Stage 3C matched live development validation for Strategies A-D under P1-A and P1-B."""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

from switchboard.config import (  # noqa: E402
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import RoutingStrategyId  # noqa: E402
from switchboard.executors import OllamaExecutor, build_dev_corpus  # noqa: E402
from switchboard.executors.calculator import parse_strict_decimal  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
    ps_result_to_residency_observation,
)
from switchboard.executors.retrieval import DeterministicBM25Retriever  # noqa: E402
from switchboard.planner import WorkflowKind  # noqa: E402
from switchboard.resource_guard import (  # noqa: E402
    NvidiaSmiVramProvider,
    ResourceGuard,
    Win32HostRamProvider,
)
from switchboard.runtime.pipeline import SwitchboardWorkflowRunner, summarize_workflow_run  # noqa: E402
from switchboard.validators.workflow_validators import extract_normalized_decimals  # noqa: E402


def _unload_approved_models(
    transport: OllamaHttpTransport,
    approved_tags: tuple[str, ...],
    *,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Unload ONLY approved Switchboard models cleanly and verify /api/ps absence."""
    t0_ns = time.perf_counter_ns()
    ps_res = transport.get_ps(deadline_s=timeout_s)
    obs = ps_result_to_residency_observation(approved_tags[0], ps_res)
    before = [m.name for m in obs.resident_models]

    unloaded: list[str] = []
    for tag in approved_tags:
        if tag in before:
            transport.post_unload(tag, deadline_s=timeout_s)
            unloaded.append(tag)

    deadline_ns = time.perf_counter_ns() + int(timeout_s * 1_000_000_000)
    after: list[str] = before
    while time.perf_counter_ns() < deadline_ns:
        ps_after = transport.get_ps(deadline_s=2.0)
        obs_after = ps_result_to_residency_observation(approved_tags[0], ps_after)
        after = [m.name for m in obs_after.resident_models]
        if not any(tag in after for tag in approved_tags):
            break
        time.sleep(0.05)

    return {
        "before_resident": before,
        "unloaded_approved": unloaded,
        "after_resident": after,
        "unrelated_preserved": [m for m in after if m not in approved_tags],
        "cleanup_ms": round((time.perf_counter_ns() - t0_ns) / 1_000_000, 3),
    }


def _check_post_run_correctness(
    task: dict[str, Any],
    summary: dict[str, Any],
) -> tuple[bool, str]:
    """Independently check task correctness strictly after workflow completion."""
    if summary["terminal_outcome"] != "ANSWER":
        return False, f"Terminal outcome {summary['terminal_outcome']} != ANSWER"

    if task["workflow"] == WorkflowKind.W1:
        exp = str(task["expected_amount"])
        calc = summary.get("calculated_amount")
        draft = summary.get("draft_final_amount")
        ok = calc == exp and draft == exp
        return ok, f"calculated={calc}, draft={draft}, expected={exp}"

    answer = str(summary.get("answer") or "")
    answer_nums = extract_normalized_decimals(answer)
    expected_nums = {parse_strict_decimal(n).normalize() for n in task["expected_numbers"]}
    citations = summary.get("verified_citations") or []
    key_points = summary.get("key_points") or []
    ok = expected_nums.issubset(answer_nums) and len(citations) >= 1 and len(key_points) >= 1
    return (
        ok,
        f"answer_nums={[str(x) for x in sorted(answer_nums)]}, "
        f"expected={[str(x) for x in sorted(expected_nums)]}, "
        f"citations={len(citations)}, key_points={len(key_points)}",
    )


def compute_aggregates(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Recompute per-(regime, strategy) summary statistics purely from raw run records."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rec in records:
        key = (str(rec["regime"]), str(rec["routing_strategy"]))
        grouped.setdefault(key, []).append(rec)

    out: dict[str, dict[str, Any]] = {}
    for (regime, strat), group in sorted(grouped.items()):
        label = f"{regime}:{strat}"
        latencies = sorted(float(r["total_wall_ms"]) for r in group)
        p50 = (
            latencies[len(latencies) // 2]
            if len(latencies) % 2 == 1
            else ((latencies[len(latencies) // 2 - 1] + latencies[len(latencies) // 2]) / 2.0)
        )
        out[label] = {
            "regime": regime,
            "strategy": strat,
            "total_runs": len(group),
            "correct_count": sum(1 for r in group if r["task_correct"]),
            "answer_count": sum(1 for r in group if r["terminal_outcome"] == "ANSWER"),
            "failed_count": sum(1 for r in group if r["terminal_outcome"] == "FAILED"),
            "mean_wall_ms": round(sum(latencies) / len(latencies), 3),
            "p50_wall_ms": round(p50, 3),
            "max_wall_ms": round(max(latencies), 3),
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
            "small_llm_calls": sum(
                1
                for r in group
                for dec in r["routing_decisions"]
                if dec["selected_tier"] == "small"
            ),
            "large_llm_calls": sum(
                1
                for r in group
                for dec in r["routing_decisions"]
                if dec["selected_tier"] == "large"
            ),
            "failure_messages": [
                f"{r['task_key']}: {f['step_id']}: {f['message']}"
                for r in group
                for f in r["validation_failures"]
            ],
        }
    return out


def main() -> int:
    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = results_dir / f"stage3c_routing_live_{run_ts}.jsonl"
    summary_path = results_dir / f"stage3c_routing_summary_{run_ts}.json"

    p1a_cfg = build_p1a_single_residency_config()
    p1b_cfg = build_p1b_simultaneous_residency_config()
    approved_tags = (p1a_cfg.small_model.tag, p1a_cfg.large_model.tag)

    guard = ResourceGuard.create_default()
    ram_before = Win32HostRamProvider().read_ram()
    vram_before = NvidiaSmiVramProvider().read_vram()
    admin_transport = OllamaHttpTransport(OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url))

    try:
        tags_res = admin_transport.get_tags()
        if not tags_res.ok or tags_res.data is None:
            raise RuntimeError("Preflight /api/tags failed")
        installed_digests = {m.name: m.digest for m in tags_res.data.models}
        for model in (p1a_cfg.small_model, p1a_cfg.large_model):
            if installed_digests.get(model.tag) != model.digest:
                raise RuntimeError(f"Digest mismatch for {model.tag}")

        initial_cleanup = _unload_approved_models(admin_transport, approved_tags)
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
                    "Compute Week 1 withdrawal 90 percent tuition refund on "
                    "2000.00 USD tuition paid."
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

        regimes = (
            ("P1-A", p1a_cfg),
            ("P1-B", p1b_cfg),
        )
        strategies = (
            RoutingStrategyId.A,
            RoutingStrategyId.B,
            RoutingStrategyId.C,
            RoutingStrategyId.D,
        )

        records: list[dict[str, Any]] = []
        block_cleanups: list[dict[str, Any]] = []

        for regime_name, cfg in regimes:
            executor = OllamaExecutor(config=cfg, resource_guard=guard)
            runners = {
                WorkflowKind.W1: SwitchboardWorkflowRunner(
                    workflow_kind=WorkflowKind.W1,
                    config=cfg,
                    llm_executor=executor,
                    retriever=retriever,
                    top_k=2,
                    response_format="json",
                ),
                WorkflowKind.W2: SwitchboardWorkflowRunner(
                    workflow_kind=WorkflowKind.W2,
                    config=cfg,
                    llm_executor=executor,
                    retriever=retriever,
                    top_k=2,
                    response_format="json",
                ),
            }
            try:
                for strategy in strategies:
                    cleanup = _unload_approved_models(admin_transport, approved_tags)
                    cleanup["block"] = f"{regime_name}:{strategy.value}"
                    block_cleanups.append(cleanup)

                    for task in tasks:
                        run_id = (
                            f"s3c-{regime_name.lower()}-{strategy.value.lower()}-"
                            f"{task['task_key']}-{run_ts}"
                        )
                        # Expected answers are never passed into runner.run() or routers.
                        state = runners[task["workflow"]].run(
                            run_id=run_id,
                            query=task["query"],
                            routing_strategy=strategy,
                        )
                        summary = summarize_workflow_run(
                            state,
                            config=cfg,
                            expected_amount=task.get("expected_amount"),
                        )
                        task_correct, check_detail = _check_post_run_correctness(task, summary)
                        summary["regime"] = regime_name
                        summary["task_key"] = task["task_key"]
                        summary["task_correct"] = task_correct
                        summary["correctness_detail"] = check_detail
                        records.append(summary)
                        print(
                            f"[{regime_name}][{strategy.value}] {task['task_key']}: "
                            f"{summary['terminal_outcome']} correct={task_correct} "
                            f"wall={summary['total_wall_ms']}ms esc={summary['total_escalations']}"
                        )
            finally:
                executor.close()

        final_cleanup = _unload_approved_models(admin_transport, approved_tags)
    finally:
        admin_transport.close()

    ram_after = Win32HostRamProvider().read_ram()
    vram_after = NvidiaSmiVramProvider().read_vram()

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    aggregates = compute_aggregates(records)
    summary_payload = {
        "run_timestamp_utc": run_ts,
        "evidence_status": "development_smoke_evidence_not_final_benchmark",
        "corpus_id": corpus.corpus_id,
        "corpus_hash": corpus.corpus_hash,
        "small_model": p1a_cfg.small_model.model_dump(mode="json"),
        "large_model": p1a_cfg.large_model.model_dump(mode="json"),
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
        "total_runs": len(records),
        "by_regime_strategy": aggregates,
        "runs": records,
    }
    summary_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")
    print(f"WROTE {jsonl_path}")
    print(f"WROTE {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
