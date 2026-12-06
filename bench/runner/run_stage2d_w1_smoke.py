"""Bounded live W1 workflow smoke runner for Stage 2D."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Ensure src is importable when executed directly as a script.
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
from switchboard.resource_guard import (  # noqa: E402
    NvidiaSmiVramProvider,
    ResourceGuard,
    Win32HostRamProvider,
)
from switchboard.runtime import W1WorkflowRunner, summarize_w1_run  # noqa: E402


def main() -> int:
    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = results_dir / f"stage2d_w1_live_{run_ts}.jsonl"
    summary_path = results_dir / f"stage2d_w1_summary_{run_ts}.json"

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
    runner = W1WorkflowRunner(
        config=config,
        llm_executor=executor,
        retriever=retriever,
        top_k=2,
    )

    cases: tuple[dict[str, Any], ...] = (
        {
            "run_id": f"stage2d-small-attendance-{run_ts}",
            "tier": ModelTier.SMALL,
            "query": ("Calculate medical condonation makeup lab fee for 2 missed laboratories."),
            "expected_amount": "55.00",
        },
        {
            "run_id": f"stage2d-small-refund-{run_ts}",
            "tier": ModelTier.SMALL,
            "query": (
                "Compute Week 1 withdrawal 90 percent tuition refund on 2000.00 USD tuition paid."
            ),
            "expected_amount": "1750.00",
        },
        {
            "run_id": f"stage2d-large-attendance-{run_ts}",
            "tier": ModelTier.LARGE,
            "query": ("Calculate medical condonation makeup lab fee for 2 missed laboratories."),
            "expected_amount": "55.00",
        },
        {
            "run_id": f"stage2d-large-cap-{run_ts}",
            "tier": ModelTier.LARGE,
            "query": ("Calculate medical condonation makeup lab fee for 7 missed laboratories."),
            "expected_amount": "100.00",
        },
        {
            "run_id": f"stage2d-small-abstain-{run_ts}",
            "tier": ModelTier.SMALL,
            "query": "Martian docking permit surcharge calculation",
            "expected_amount": None,
        },
    )

    records: list[dict[str, Any]] = []
    try:
        for case in cases:
            state = runner.run(
                run_id=case["run_id"],
                query=case["query"],
                fixed_model_tier=case["tier"],
            )
            record = summarize_w1_run(
                state,
                config=config,
                expected_amount=case["expected_amount"],
            )
            records.append(record)
    finally:
        executor.close()

    with jsonl_path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    summary_payload = {
        "run_timestamp_utc": run_ts,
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
        "runs": records,
    }
    summary_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")
    print(f"WROTE {jsonl_path}")
    print(f"WROTE {summary_path}")
    print(json.dumps(summary_payload["outcome_counts"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
