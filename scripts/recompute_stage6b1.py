"""Independently recompute and verify all Stage 6B.1 artifacts without model inference."""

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
from bench.eval.fixtures import run_evaluator_fixture_validation  # noqa: E402
from bench.eval.schema import BenchmarkRunArtifact  # noqa: E402
from bench.eval.statistics import build_statistical_readiness_report  # noqa: E402
from bench.runner.benchmark_adapter import BenchmarkTaskAdapter  # noqa: E402

from switchboard.router.calibration import (  # noqa: E402
    DevCalibrationArtifact,
    DevCalibrationEpisode,
)


def _sha256_path(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_stage6b1_artifacts(stage6b1_dir: Path | None = None) -> dict[str, Any]:
    """Recompute Stage 6B.1 fixture, rescored Stage 6B, calibration, and live dev parity."""
    target_dir = stage6b1_dir or (REPO / "bench/results/stage6b1")
    stage6b_dir = REPO / "bench/results/stage6b"
    dataset_root = REPO / "bench/datasets/v1.0.0"

    # 0. Verify frozen Stage 6B historical artifacts remain untouched
    stage6b_raw = sorted(stage6b_dir.glob("stage6b_live_dev_runs_*Z.jsonl"))
    assert len(stage6b_raw) == 1
    assert (stage6b_dir / "evaluator_fixture_validation.json").exists()

    # 1. Phase 2: 32-fixture reconciled evaluator validation parity
    fix_path = target_dir / "stage6b1_fixture_validation.json"
    stored_fix = json.loads(fix_path.read_text(encoding="utf-8"))
    records, stats = run_evaluator_fixture_validation(dataset_root)
    assert stats.model_dump(mode="json") == stored_fix["summary"], "Fixture summary mismatch"
    assert records == stored_fix["fixtures"], "Fixture record detail mismatch"
    assert stats.total_fixtures == 32
    assert stats.resolved_fixtures == 30
    assert stats.unresolved_fixtures == 2
    assert stats.resolved_only.f1 == 1.0
    assert stats.strict_binary.f1 == 1.0

    # 2. Phase 2/3: Rescored Stage 6B 63 live runs parity under stage6b1_eval_v2
    adapter = BenchmarkTaskAdapter(dataset_root=dataset_root, calibration_path=None, split="dev")
    gt = load_ground_truth_map(dataset_root, "dev")
    docs = load_corpus_doc_map(dataset_root, "dev")
    task_doc_ids = adapter.task_doc_ids_map()

    s6b_traces = [
        json.loads(line)
        for line in stage6b_raw[0].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    s6b_artifacts = [
        BenchmarkRunArtifact.model_validate_json(json.dumps(row["artifact"])) for row in s6b_traces
    ]
    rescored_evals, rescored_batch = evaluate_batch(
        s6b_artifacts, gt, docs, task_doc_ids=task_doc_ids
    )
    stored_rescored_evals = [
        json.loads(line)
        for line in (target_dir / "stage6b1_rescored_stage6b_eval.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert [ev.model_dump(mode="json") for ev in rescored_evals] == stored_rescored_evals
    stored_rescored_sum = json.loads(
        (target_dir / "stage6b1_rescored_stage6b_summary.json").read_text(encoding="utf-8")
    )
    assert (
        build_statistical_readiness_report(rescored_evals)["by_regime_strategy"]
        == (stored_rescored_sum["by_regime_strategy"])
    )
    assert rescored_batch == stored_rescored_sum["batch_summary"]
    assert stored_rescored_sum["held_out_inference_runs"] == 0

    failure_analysis = json.loads(
        (target_dir / "stage6b1_failure_analysis_63runs.json").read_text(encoding="utf-8")
    )
    assert sum(failure_analysis["overall_category_counts"].values()) == 63
    assert len(failure_analysis["runs"]) == 63
    assert failure_analysis["held_out_inference_runs"] == 0

    # 3. Phase 4: Dev-only top_k=4 calibration & family multiplicity parity
    cal_files = sorted(target_dir.glob("stage6b1_dev_calibration_*Z.json"))
    ep_files = sorted(target_dir.glob("stage6b1_calibration_episodes_*Z.jsonl"))
    audit_files = sorted(target_dir.glob("stage6b1_calibration_family_audit_*Z.json"))
    assert len(cal_files) == 1 and len(ep_files) == 1 and len(audit_files) == 1
    cal_art = DevCalibrationArtifact.model_validate_json(cal_files[0].read_text(encoding="utf-8"))
    cal_audit = json.loads(audit_files[0].read_text(encoding="utf-8"))
    ep_rows = [
        DevCalibrationEpisode.model_validate_json(line)
        for line in ep_files[0].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert cal_art.split == "dev"
    assert cal_art.distinct_task_count == cal_audit["selected_task_count"] == 41
    assert cal_audit["distinct_family_ids"] == 41
    assert len(cal_art.distinct_doc_families) == 41
    assert len(ep_rows) == cal_art.episode_count == 188
    assert all(ep.task_id in task_doc_ids for ep in ep_rows)
    assert _sha256_path(cal_files[0]) == cal_audit["calibration_artifact_sha256"]
    assert _sha256_path(ep_files[0]) == cal_audit["source_episodes_sha256"]
    assert cal_audit["held_out_inference_runs"] == 0

    # 4. Phase 5: 120 live dev runs parity (P1-A + P1-B across B/D/E/E_noesc/F)
    live_raw = sorted(target_dir.glob("stage6b1_live_dev_runs_*Z.jsonl"))
    live_eval = sorted(target_dir.glob("stage6b1_live_dev_eval_*Z.jsonl"))
    live_sum = sorted(target_dir.glob("stage6b1_live_dev_summary_*Z.json"))
    assert len(live_raw) == 1 and len(live_eval) == 1 and len(live_sum) == 1

    live_traces = [
        json.loads(line)
        for line in live_raw[0].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    live_artifacts = [
        BenchmarkRunArtifact.model_validate_json(json.dumps(row["artifact"])) for row in live_traces
    ]
    assert len(live_artifacts) == 120
    assert all(art.split == "dev" and art.task_id in task_doc_ids for art in live_artifacts)
    recomp_live_evals, recomp_live_batch = evaluate_batch(
        live_artifacts, gt, docs, task_doc_ids=task_doc_ids
    )
    stored_live_evals = [
        json.loads(line)
        for line in live_eval[0].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [ev.model_dump(mode="json") for ev in recomp_live_evals] == stored_live_evals
    stored_live_sum = json.loads(live_sum[0].read_text(encoding="utf-8"))
    recomp_live_stats = build_statistical_readiness_report(recomp_live_evals)
    assert recomp_live_stats["by_regime_strategy"] == stored_live_sum["by_regime_strategy"]
    assert recomp_live_stats["paired_comparisons"] == stored_live_sum["paired_comparisons"]
    assert recomp_live_batch == stored_live_sum["batch_summary"]
    assert _sha256_path(live_raw[0]) == stored_live_sum["source_raw_sha256"]
    assert stored_live_sum["calibration_sha256"] == cal_audit["calibration_artifact_sha256"]
    assert stored_live_sum["held_out_inference_runs"] == 0

    # 5. Phase 6: Blinded worksheets (non-empty, zero leakage, zero fabricated human scores)
    ws_dir = target_dir / "adjudication_worksheets"
    blind_items = [
        json.loads(line)
        for line in (ws_dir / "blinded_adjudication_items.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    tpl_rows = [
        json.loads(line)
        for line in (ws_dir / "annotations_template.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    key_rows = json.loads((ws_dir / "private_unblinding_key.json").read_text(encoding="utf-8"))
    worksheet_md = (ws_dir / "reviewer_worksheet.md").read_text(encoding="utf-8")
    assert len(blind_items) == len(tpl_rows) == len(key_rows) == 19
    assert [it["blind_id"] for it in blind_items] == sorted(it["blind_id"] for it in blind_items)
    assert all(r["rubric_score"] is None and r["semantic_verdict"] is None for r in tpl_rows)
    for item in blind_items:
        dumped = json.dumps(item)
        for forbidden in ("strategy", "model_tier", "latency", "task_id", "run_id", "P1-A", "P1-B"):
            assert forbidden not in dumped
    for forbidden in ("model_tier", "E_noesc", "P1-A", "P1-B"):
        assert forbidden not in worksheet_md

    return {
        "status": "VERIFIED",
        "held_out_inference_runs": 0,
        "fixtures": stats.model_dump(mode="json"),
        "calibration_distinct_families": cal_audit["distinct_family_ids"],
        "calibration_episodes": cal_art.episode_count,
        "live_runs": len(live_artifacts),
        "live_batch": recomp_live_batch,
        "adjudication_worksheet_items": len(blind_items),
    }


def main() -> None:
    report = verify_stage6b1_artifacts()
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
