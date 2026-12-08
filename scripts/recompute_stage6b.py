"""Independently recompute and verify all Stage 6B fixture, live eval, and statistical summaries."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from bench.eval.evaluator import (  # noqa: E402
    evaluate_batch,
    load_corpus_doc_map,
    load_ground_truth_map,
)
from bench.eval.fixtures import run_evaluator_fixture_validation_v1  # noqa: E402
from bench.eval.schema import EVALUATOR_V1_VERSION, BenchmarkRunArtifact  # noqa: E402
from bench.eval.statistics import build_statistical_readiness_report  # noqa: E402
from bench.runner.benchmark_adapter import BenchmarkTaskAdapter  # noqa: E402


def verify_stage6b_artifacts(stage6b_dir: Path | None = None) -> dict[str, Any]:
    """Recompute Stage 6B raw-to-summary parity without model inference."""
    target_dir = stage6b_dir or (REPO / "bench/results/stage6b")
    dataset_root = REPO / "bench/datasets/v1.0.0"

    # 1. Fixture recomputation parity
    fix_path = target_dir / "evaluator_fixture_validation.json"
    stored_fix = json.loads(fix_path.read_text(encoding="utf-8"))
    records, stats = run_evaluator_fixture_validation_v1(dataset_root)
    assert stats.model_dump(mode="json") == stored_fix["summary"], "Fixture summary mismatch"
    assert records == stored_fix["fixtures"], "Fixture record detail mismatch"

    # 2. Live dev raw JSONL -> eval JSONL -> statistical summary parity
    raw_files = sorted(target_dir.glob("stage6b_live_dev_runs_*Z.jsonl"))
    assert len(raw_files) == 1, f"Expected 1 live dev raw trace file, found {len(raw_files)}"
    raw_path = raw_files[0]
    stem = raw_path.stem
    eval_path = target_dir / f"{stem}_rescored_eval.jsonl"
    stat_path = target_dir / f"{stem}_rescored_summary.json"

    traces = [
        json.loads(line)
        for line in raw_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    artifacts = [
        BenchmarkRunArtifact.model_validate_json(json.dumps(row["artifact"])) for row in traces
    ]
    adapter = BenchmarkTaskAdapter(dataset_root=dataset_root, calibration_path=None, split="dev")
    gt = load_ground_truth_map(dataset_root, "dev")
    docs = load_corpus_doc_map(dataset_root, "dev")
    evals, batch_summary = evaluate_batch(
        artifacts,
        gt,
        docs,
        task_doc_ids=adapter.task_doc_ids_map(),
        evaluator_version=EVALUATOR_V1_VERSION,
    )
    recomputed_eval_dicts = [ev.model_dump(mode="json") for ev in evals]
    stored_eval_dicts = [
        json.loads(line)
        for line in eval_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert recomputed_eval_dicts == stored_eval_dicts, "Rescored eval JSONL mismatch"

    recomputed_stats = build_statistical_readiness_report(evals)
    stored_stats = json.loads(stat_path.read_text(encoding="utf-8"))
    assert recomputed_stats["by_regime_strategy"] == stored_stats["by_regime_strategy"]
    assert recomputed_stats["paired_comparisons"] == stored_stats["paired_comparisons"]
    assert batch_summary == stored_stats["batch_summary"]
    assert hashlib.sha256(raw_path.read_bytes()).hexdigest() == stored_stats["source_raw_sha256"]
    assert stored_stats["held_out_inference_runs"] == 0

    # 3. Verify blinded export parity and absence of forbidden metadata
    blind_dir = target_dir / "blinded_review_sample"
    blind_items = [
        json.loads(line)
        for line in (blind_dir / "blinded_adjudication_items.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    key_entries = json.loads(
        (blind_dir / "private_unblinding_key.json").read_text(encoding="utf-8")
    )
    assert len(blind_items) == len(key_entries) == 14
    assert [it["blind_id"] for it in blind_items] == sorted(it["blind_id"] for it in blind_items)
    for item in blind_items:
        dumped = json.dumps(item)
        for forbidden in ("strategy", "model_tier", "latency", "task_id", "run_id", "P1-A"):
            assert forbidden not in dumped, f"Blinded item leaked {forbidden}"

    return {
        "status": "PASS",
        "fixtures_checked": stats.total_fixtures,
        "live_dev_runs_checked": len(artifacts),
        "blinded_items_checked": len(blind_items),
        "held_out_inference_runs": 0,
    }


def main() -> int:
    report = verify_stage6b_artifacts()
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
