"""Bounded Stage 2F evaluation of Ollama native structured JSON across W1 & W2."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

from switchboard.config import build_p1a_single_residency_config  # noqa: E402
from switchboard.contracts import ModelTier  # noqa: E402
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
from switchboard.runtime.pipeline import execute_workflow  # noqa: E402


def main() -> int:
    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = results_dir / f"stage2f_structured_json_live_{run_ts}.jsonl"
    summary_path = results_dir / f"stage2f_structured_json_summary_{run_ts}.json"

    config = build_p1a_single_residency_config()
    ram_snap = Win32HostRamProvider().read_ram()
    vram_snap = NvidiaSmiVramProvider().read_vram()
    guard = ResourceGuard.create_default()
    executor = OllamaExecutor(config=config, resource_guard=guard)
    preflight_obs = executor.observe_residency(config.small_model)
    preflight_transport = OllamaHttpTransport(
        OllamaTransportConfig(base_url=config.ollama_base_url)
    )
    try:
        tags_res = preflight_transport.get_tags()
    finally:
        preflight_transport.close()

    corpus = build_dev_corpus()
    retriever = DeterministicBM25Retriever(corpus)

    w1_att_q = "Calculate medical condonation makeup lab fee for 2 missed laboratories."
    w1_ref_q = "Compute Week 1 withdrawal 90 percent tuition refund on 2000.00 USD tuition paid."
    w1_cap_q = "Calculate medical condonation makeup lab fee for 7 missed laboratories."
    w2_lib_q = (
        "How many general circulation volumes can undergraduate students borrow and for how "
        "many calendar days?"
    )
    w2_lab_q = (
        "For how many hour blocks may GPU workstations be reserved and when are idle sessions "
        "reclaimed?"
    )

    cases: tuple[dict[str, Any], ...] = (
        # Small (1.5B) W1 matched + abstain
        {
            "run_id": f"s2f-json-small-w1-att-{run_ts}",
            "task_key": "w1_attendance",
            "workflow": WorkflowKind.W1,
            "tier": ModelTier.SMALL,
            "query": w1_att_q,
            "expected_amount": "55.00",
        },
        {
            "run_id": f"s2f-json-small-w1-ref-{run_ts}",
            "task_key": "w1_tuition_refund",
            "workflow": WorkflowKind.W1,
            "tier": ModelTier.SMALL,
            "query": w1_ref_q,
            "expected_amount": "1750.00",
        },
        {
            "run_id": f"s2f-json-small-w1-cap-{run_ts}",
            "task_key": "w1_attendance_cap",
            "workflow": WorkflowKind.W1,
            "tier": ModelTier.SMALL,
            "query": w1_cap_q,
            "expected_amount": "100.00",
        },
        # Small (1.5B) W2 matched + abstain
        {
            "run_id": f"s2f-json-small-w2-lib-{run_ts}",
            "task_key": "w2_library",
            "workflow": WorkflowKind.W2,
            "tier": ModelTier.SMALL,
            "query": w2_lib_q,
            "expected_amount": None,
        },
        {
            "run_id": f"s2f-json-small-w2-lab-{run_ts}",
            "task_key": "w2_compute_lab",
            "workflow": WorkflowKind.W2,
            "tier": ModelTier.SMALL,
            "query": w2_lab_q,
            "expected_amount": None,
        },
        {
            "run_id": f"s2f-json-small-w2-abs-{run_ts}",
            "task_key": "w2_abstain",
            "workflow": WorkflowKind.W2,
            "tier": ModelTier.SMALL,
            "query": "Martian conservatory botanical telemetry calibration",
            "expected_amount": None,
        },
        # Large (7B) W1 matched
        {
            "run_id": f"s2f-json-large-w1-att-{run_ts}",
            "task_key": "w1_attendance",
            "workflow": WorkflowKind.W1,
            "tier": ModelTier.LARGE,
            "query": w1_att_q,
            "expected_amount": "55.00",
        },
        {
            "run_id": f"s2f-json-large-w1-ref-{run_ts}",
            "task_key": "w1_tuition_refund",
            "workflow": WorkflowKind.W1,
            "tier": ModelTier.LARGE,
            "query": w1_ref_q,
            "expected_amount": "1750.00",
        },
        {
            "run_id": f"s2f-json-large-w1-cap-{run_ts}",
            "task_key": "w1_attendance_cap",
            "workflow": WorkflowKind.W1,
            "tier": ModelTier.LARGE,
            "query": w1_cap_q,
            "expected_amount": "100.00",
        },
        # Large (7B) W2 matched + W1 abstain
        {
            "run_id": f"s2f-json-large-w2-lib-{run_ts}",
            "task_key": "w2_library",
            "workflow": WorkflowKind.W2,
            "tier": ModelTier.LARGE,
            "query": w2_lib_q,
            "expected_amount": None,
        },
        {
            "run_id": f"s2f-json-large-w2-lab-{run_ts}",
            "task_key": "w2_compute_lab",
            "workflow": WorkflowKind.W2,
            "tier": ModelTier.LARGE,
            "query": w2_lab_q,
            "expected_amount": None,
        },
        {
            "run_id": f"s2f-json-large-w1-abs-{run_ts}",
            "task_key": "w1_abstain",
            "workflow": WorkflowKind.W1,
            "tier": ModelTier.LARGE,
            "query": "Orbital propellant xenon docking calibration",
            "expected_amount": None,
        },
    )

    records: list[dict[str, Any]] = []
    try:
        for case in cases:
            _state, summary = execute_workflow(
                workflow_kind=case["workflow"],
                run_id=case["run_id"],
                query=case["query"],
                config=config,
                llm_executor=executor,
                retriever=retriever,
                fixed_model_tier=case["tier"],
                top_k=2,
                response_format="json",
                expected_amount=case["expected_amount"],
            )
            summary["task_key"] = case["task_key"]
            summary["response_format"] = "json"
            records.append(summary)
    finally:
        executor.close()

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    summary_payload = {
        "run_timestamp_utc": run_ts,
        "response_format": "json",
        "corpus_id": corpus.corpus_id,
        "corpus_hash": corpus.corpus_hash,
        "small_model": config.small_model.model_dump(mode="json"),
        "large_model": config.large_model.model_dump(mode="json"),
        "preflight_resources": {
            "host_ram": ram_snap.model_dump(mode="json"),
            "gpu_vram": vram_snap.model_dump(mode="json"),
            "tags_ok": tags_res.error is None,
            "residency_status": preflight_obs.status.value,
            "resident_models_before": [m.name for m in preflight_obs.resident_models],
        },
        "total_runs": len(records),
        "outcome_counts": {
            outcome: sum(1 for r in records if r["terminal_outcome"] == outcome)
            for outcome in ("ANSWER", "ABSTAIN", "REFUSE", "FAILED")
        },
        "by_tier": {
            tier: {
                outcome: sum(
                    1
                    for r in records
                    if r["model_tier"] == tier and r["terminal_outcome"] == outcome
                )
                for outcome in ("ANSWER", "ABSTAIN", "REFUSE", "FAILED")
            }
            for tier in ("small", "large")
        },
        "runs": records,
    }
    summary_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")
    print(f"WROTE {jsonl_path}")
    print(f"WROTE {summary_path}")
    print(json.dumps(summary_payload["by_tier"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
