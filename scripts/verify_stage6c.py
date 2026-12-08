"""Verify the review candidate, historical scoring and no held-out execution; no inference."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from bench.eval.evaluator import load_corpus_doc_map, load_ground_truth_map  # noqa: E402
from bench.eval.fixtures import build_validation_fixtures  # noqa: E402
from bench.eval.schema import BenchmarkRunArtifact  # noqa: E402
from bench.protocol.evaluation import evaluate  # noqa: E402
from bench.protocol.manifest import DATASET, FROZEN, config, rows, sha, verify_freeze  # noqa: E402


def verify() -> dict[str, Any]:
    freeze = verify_freeze()
    cfg = config()
    plan = rows(FROZEN / "runs.jsonl")
    assert len({r["task_id"] for r in plan}) == 72
    assert all(r["split"] == "held_out" for r in plan)
    assert (
        subprocess.run(
            ["git", "rev-parse", "--verify", "refs/tags/bench-v1"], capture_output=True
        ).returncode
        != 0
    ), "Stage 6C must leave tag absent"
    truth, docs = load_ground_truth_map(DATASET, "dev"), load_corpus_doc_map(DATASET, "dev")
    tasks = {r["task_id"]: r["document_ids"] for r in rows(DATASET / "dev/tasks.jsonl")}
    for fixture in build_validation_fixtures(DATASET):
        result = evaluate(
            fixture.artifact, truth[fixture.artifact.task_id], docs, tasks[fixture.artifact.task_id]
        )
        assert result.verdict == fixture.expected_verdict, fixture.fixture_id
    history = {}
    for stage, pattern in (
        ("stage6b", "stage6b_live_dev_runs_*Z.jsonl"),
        ("stage6b1", "stage6b1_live_dev_runs_*Z.jsonl"),
        ("stage6b2", "live_dev_runs.jsonl"),
    ):
        path = next((ROOT / "bench/results" / stage).glob(pattern))
        scored = []
        for row in rows(path):
            artifact = BenchmarkRunArtifact.model_validate_json(json.dumps(row["artifact"]))
            scored.append(
                evaluate(artifact, truth[artifact.task_id], docs, tasks[artifact.task_id])
            )
        history[stage] = {
            "n": len(scored),
            "pass": sum(e.task_correct for e in scored),
            "unresolved": sum(e.unresolved_semantic for e in scored),
        }
    assert history == {
        "stage6b": {"n": 63, "pass": 20, "unresolved": 2},
        "stage6b1": {"n": 120, "pass": 66, "unresolved": 4},
        "stage6b2": {"n": 120, "pass": 70, "unresolved": 12},
    }
    ci = json.loads((ROOT / "bench/results/stage6c/stage6b2_hosted_ci.json").read_text())
    assert ci["run"]["head_sha"] == cfg["source_base_commit"]
    assert {j["name"] for j in ci["jobs"]["jobs"] if j["conclusion"] == "success"} == {
        "quality-gates (ubuntu-latest)",
        "quality-gates (windows-latest)",
    }
    for path in (ROOT / "bench/results/stage6c").glob("**/records/*.json"):
        raw = json.loads(path.read_text())
        assert raw["is_simulated"] and raw["cell"]["split"] == "dev", path
    return {
        "status": "VERIFIED_REVIEW_CANDIDATE",
        "frozen_artifacts": len(freeze["files"]),
        "freeze_sha256": sha(FROZEN / "freeze_manifest.json"),
        "base_commit": cfg["source_base_commit"],
        "planned_executions": len(plan),
        "historical_v4": history,
        "held_out_inference_runs": 0,
        "bench_v1_tag_exists": False,
    }


if __name__ == "__main__":
    print(json.dumps(verify(), indent=2))
