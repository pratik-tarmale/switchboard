"""Stage 6B bounded dev-only benchmark integration, live runs, and independent recomputation."""

from __future__ import annotations

import argparse
import hashlib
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

from bench.eval.blinded import export_blinded_bundle  # noqa: E402
from bench.eval.evaluator import (  # noqa: E402
    evaluate_batch,
    load_corpus_doc_map,
    load_ground_truth_map,
)
from bench.eval.fixtures import run_evaluator_fixture_validation  # noqa: E402
from bench.eval.schema import BenchmarkRunArtifact, EvaluationVerdict  # noqa: E402
from bench.eval.statistics import build_statistical_readiness_report  # noqa: E402
from bench.runner.benchmark_adapter import BenchmarkTaskAdapter, StrategyVariant  # noqa: E402
from bench.runner.run_stage3c_live_eval import _unload_approved_models  # noqa: E402

from switchboard.config import build_p1a_single_residency_config  # noqa: E402
from switchboard.executors import OllamaExecutor  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
)
from switchboard.resource_guard import (  # noqa: E402
    NvidiaSmiVramProvider,
    ResourceGuard,
    Win32HostRamProvider,
)

DATASET_ROOT = _REPO_ROOT / "bench/datasets/v1.0.0"
DEFAULT_CALIBRATION = _REPO_ROOT / "bench/results/stage4d_dev_calibration_20261207T090924Z.json"
OUT_DIR = _REPO_ROOT / "bench/results/stage6b"

STRATIFIED_LIVE_DEV_TASKS: tuple[str, ...] = (
    "smoke_w1_attendance",
    "dev_w1_ref_10_summer_engineering",
    "task_003_2",
    "task_003_1",
    "dev_w2_01_shuttle_pass",
    "task_001_1",
    "task_001_2",
    "task_004_1",
    "task_004_2",
)
STRATEGIES_A_TO_F: tuple[StrategyVariant, ...] = ("A", "B", "C", "D", "E", "E_noesc", "F")


def _write_json(path: Path, payload: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_fixture_and_blinded_pipeline(out_dir: Path = OUT_DIR) -> dict[str, Any]:
    """Run independent validation fixtures cleanly offline and store raw + confusion metrics."""
    fixture_records, stats = run_evaluator_fixture_validation(DATASET_ROOT)
    payload = {
        "schema_version": "stage6b_fixture_validation_v1",
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dataset_sha256sums": hashlib.sha256(
            (DATASET_ROOT / "SHA256SUMS.json").read_bytes()
        ).hexdigest(),
        "held_out_inference_runs": 0,
        "summary": stats.model_dump(mode="json"),
        "fixtures": fixture_records,
    }
    sha = _write_json(out_dir / "evaluator_fixture_validation.json", payload)
    payload["artifact_sha256"] = sha
    return payload


def score_raw_traces_jsonl(
    *,
    raw_jsonl_path: Path,
    eval_out_jsonl: Path,
    stat_out_json: Path,
    blinded_dir: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Independently re-evaluate preserved raw run JSONL traces and recompute all statistics."""
    traces = [
        json.loads(line)
        for line in raw_jsonl_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    artifacts = [
        BenchmarkRunArtifact.model_validate_json(json.dumps(row["artifact"])) for row in traces
    ]
    adapter = BenchmarkTaskAdapter(dataset_root=DATASET_ROOT, calibration_path=None, split="dev")
    gt = load_ground_truth_map(DATASET_ROOT, "dev")
    docs = load_corpus_doc_map(DATASET_ROOT, "dev")

    evals, batch_summary = evaluate_batch(
        artifacts, gt, docs, task_doc_ids=adapter.task_doc_ids_map()
    )
    eval_out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    eval_out_jsonl.write_text(
        "".join(
            json.dumps(ev.model_dump(mode="json"), ensure_ascii=True, sort_keys=True) + "\n"
            for ev in evals
        ),
        encoding="utf-8",
    )

    stats_report = build_statistical_readiness_report(evals)
    stats_report["source_raw_jsonl"] = str(raw_jsonl_path.relative_to(_REPO_ROOT)).replace(
        "\\", "/"
    )
    stats_report["source_raw_sha256"] = hashlib.sha256(raw_jsonl_path.read_bytes()).hexdigest()
    stats_report["batch_summary"] = batch_summary
    _write_json(stat_out_json, stats_report)

    if blinded_dir is not None:
        # Export all UNRESOLVED items plus a deterministic sample across strategies/workflows
        unresolved_ids = {ev.run_id for ev in evals if ev.verdict == EvaluationVerdict.UNRESOLVED}
        sample_arts = [
            art for idx, art in enumerate(artifacts) if art.run_id in unresolved_ids or idx % 5 == 0
        ]
        sample_evals = [ev for ev in evals if ev.run_id in {art.run_id for art in sample_arts}]
        export_blinded_bundle(
            artifacts=sample_arts,
            evaluations=sample_evals,
            corpus_docs=docs,
            task_doc_ids=adapter.task_doc_ids_map(),
            output_dir=blinded_dir,
            only_unresolved_or_sample=False,
        )

    return [ev.model_dump(mode="json") for ev in evals], stats_report


def run_bounded_live_dev_validation(
    *,
    out_dir: Path = OUT_DIR,
    calibration_path: Path = DEFAULT_CALIBRATION,
) -> dict[str, Any]:
    """Run stratified live P1-A dev sweep across A-F/E_noesc; never touch held-out."""
    cfg = build_p1a_single_residency_config()
    approved_tags = (cfg.small_model.tag, cfg.large_model.tag)
    adapter = BenchmarkTaskAdapter(
        dataset_root=DATASET_ROOT, calibration_path=calibration_path, split="dev"
    )

    guard = ResourceGuard.create_default()
    ram_before = Win32HostRamProvider().read_ram()
    vram_before = NvidiaSmiVramProvider().read_vram()
    admin = OllamaHttpTransport(OllamaTransportConfig(base_url=cfg.ollama_base_url))
    llm_exec = OllamaExecutor(config=cfg, resource_guard=guard)

    ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    raw_jsonl = out_dir / f"stage6b_live_dev_runs_{ts}.jsonl"
    eval_jsonl = out_dir / f"stage6b_live_dev_eval_{ts}.jsonl"
    summary_json = out_dir / f"stage6b_live_dev_summary_{ts}.json"
    blinded_dir = out_dir / "blinded_review_sample"

    pre_cleanup = _unload_approved_models(admin, approved_tags)
    try:
        artifacts, _ = adapter.run_dev_sweep(
            strategies=STRATEGIES_A_TO_F,
            task_ids=STRATIFIED_LIVE_DEV_TASKS,
            config=cfg,
            llm_executor=llm_exec,
            regime_label="P1-A",
            run_tag=f"live_{ts}",
            jsonl_out=raw_jsonl,
        )
    finally:
        llm_exec.close()
        post_cleanup = _unload_approved_models(admin, approved_tags)
        admin.close()

    ram_after = Win32HostRamProvider().read_ram()
    vram_after = NvidiaSmiVramProvider().read_vram()

    _, stats_report = score_raw_traces_jsonl(
        raw_jsonl_path=raw_jsonl,
        eval_out_jsonl=eval_jsonl,
        stat_out_json=summary_json,
        blinded_dir=blinded_dir,
    )
    stats_report["created_utc"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stats_report["calibration_artifact"] = str(calibration_path.relative_to(_REPO_ROOT)).replace(
        "\\", "/"
    )
    stats_report["stratified_dev_task_ids"] = list(STRATIFIED_LIVE_DEV_TASKS)
    stats_report["strategies"] = list(STRATEGIES_A_TO_F)
    stats_report["preflight_resources"] = {
        "host_ram": ram_before.model_dump(mode="json"),
        "gpu_vram": vram_before.model_dump(mode="json"),
        "cleanup": pre_cleanup,
    }
    stats_report["postflight_resources"] = {
        "host_ram": ram_after.model_dump(mode="json"),
        "gpu_vram": vram_after.model_dump(mode="json"),
        "cleanup": post_cleanup,
    }
    _write_json(summary_json, stats_report)
    print(f"Completed {len(artifacts)} live dev runs -> {summary_json}")
    return stats_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures-only", action="store_true")
    parser.add_argument("--run-live", action="store_true")
    parser.add_argument("--rescore-raw", type=Path, default=None)
    parser.add_argument("--calibration-json", type=Path, default=DEFAULT_CALIBRATION)
    args = parser.parse_args(argv)

    fix_payload = run_fixture_and_blinded_pipeline(OUT_DIR)
    print("Fixture validation stats:", json.dumps(fix_payload["summary"], indent=2))

    if args.rescore_raw is not None:
        raw_p = (
            args.rescore_raw if args.rescore_raw.is_absolute() else (_REPO_ROOT / args.rescore_raw)
        )
        stem = raw_p.stem
        _, stats = score_raw_traces_jsonl(
            raw_jsonl_path=raw_p,
            eval_out_jsonl=raw_p.parent / f"{stem}_rescored_eval.jsonl",
            stat_out_json=raw_p.parent / f"{stem}_rescored_summary.json",
            blinded_dir=OUT_DIR / "blinded_review_sample",
        )
        print("Rescored raw traces:", json.dumps(stats["batch_summary"], indent=2))
        return 0

    if args.run_live:
        cal_p = (
            args.calibration_json
            if args.calibration_json.is_absolute()
            else (_REPO_ROOT / args.calibration_json)
        )
        run_bounded_live_dev_validation(out_dir=OUT_DIR, calibration_path=cal_p)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
