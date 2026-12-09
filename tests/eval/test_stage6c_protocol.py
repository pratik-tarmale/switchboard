"""Synthetic/dev-only orchestration and statistical correctness regressions."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from bench.eval.evaluator import evaluate_single_run, load_corpus_doc_map, load_ground_truth_map
from bench.eval.fixtures import build_validation_fixtures
from bench.eval.schema import EVALUATOR_V3_VERSION, EvaluationVerdict
from bench.protocol.adjudication import reconcile
from bench.protocol.analysis import paired
from bench.protocol.diagnostics import routing
from bench.protocol.evaluation import evaluate
from bench.protocol.execution import execute_cell, inputs
from bench.protocol.journal import Journal, read_event_prefix
from bench.protocol.manifest import (
    DATASET,
    FROZEN,
    base_plan,
    build_plan,
    config,
    require_reviewed_tag,
    rows,
    verify_freeze,
    verify_locked_environment,
)
from bench.runner.run_benchmark_v1 import run


def test_matrix_repeat_counterbalance_and_identity() -> None:
    verify_freeze()
    plan = rows(FROZEN / "runs.jsonl")
    assert len(plan) == len({r["run_id"] for r in plan}) == 6480
    assert sum(r["phase"] == "base" for r in plan) == 2592
    for panel in ["base", "no_escalation", "ablations", "retention"]:
        cells = [r for r in plan if r.get("panel_id", "base") == panel]
        counts = Counter((r["variant"], r["position"]) for r in cells)
        assert max(counts.values()) == min(counts.values())
    cfg = config()
    assert build_plan(["z", "a"], cfg, split="dev") == build_plan(
        ["a", "z"], {**cfg, "variants": dict(reversed(list(cfg["variants"].items())))}, split="dev"
    )
    assert build_plan(["z", "a"], config(), split="dev") == build_plan(
        ["a", "z"], config(), split="dev"
    )


def test_gate_precedes_output_or_executor_construction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def absent_tag(*args: object, **kwargs: object) -> str:
        raise subprocess.CalledProcessError(128, ["git", "cat-file"])

    monkeypatch.setattr("bench.protocol.manifest.subprocess.check_output", absent_tag)
    with pytest.raises(PermissionError):
        require_reviewed_tag()
    with pytest.raises(PermissionError):
        run(tmp_path / "must_not_exist", live=True)
    assert not (tmp_path / "must_not_exist").exists()
    with pytest.raises(PermissionError):
        inputs("held_out")


def test_base_phase_is_exact_stable_projection_without_controls() -> None:
    full = rows(FROZEN / "runs.jsonl")
    base = base_plan(full)
    assert len(base) == len({c["run_id"] for c in base}) == 2592
    assert base == [c for c in full if c["phase"] == "base"]
    assert Counter(c["variant"] for c in base) == dict.fromkeys("ABCDEF", 432)
    assert [c["sequence"] for c in base] == sorted(c["sequence"] for c in base)


def test_mock_base_batches_and_analysis_defer_controls(tmp_path: Path) -> None:
    from bench.protocol.recompute import recompute

    assert run(tmp_path, base_only=True, batch_size=2)["new"] == 2
    assert run(tmp_path, base_only=True, batch_size=2)["already_complete"] == 2
    journal_records = [json.loads(p.read_text()) for p in (tmp_path / "records").glob("*.json")]
    assert all(r["cell"]["variant"] in "ABCDEF" for r in journal_records)
    result = recompute(tmp_path, held_out=False, base_only=True)
    assert result["completed"] == 4 and result["planned"] == 4


def test_locked_runtime_dependencies_match_installed_environment() -> None:
    verified = verify_locked_environment()
    assert "pydantic" in verified and "httpx" in verified


def test_live_dev_interruption_is_not_mislabelled_simulated(tmp_path: Path) -> None:
    cell = build_plan(["dev_fixture"], config(), split="dev")[0]
    journal = Journal(tmp_path, "live-dev-fixture")
    assert journal.begin(cell, is_simulated=False)
    assert journal.recover_interrupted() == 1
    assert journal.verify()[0]["is_simulated"] is False


def test_safe_batch_stops_between_cells_and_resumes_without_repeat(tmp_path: Path) -> None:
    first = run(tmp_path, batch_size=1)
    assert first == {"new": 1, "already_complete": 0, "verified": 1}
    second = run(tmp_path, batch_size=1)
    assert second == {"new": 1, "already_complete": 1, "verified": 2}


def test_live_development_cannot_replace_held_out_or_mix_mock_results(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="development plan"):
        run(tmp_path, live=True, real_dev=True)
    run(tmp_path, batch_size=1)
    record = json.loads(next((tmp_path / "records").glob("*.json")).read_text())
    plan_path = tmp_path / "live_plan.jsonl"
    plan_path.write_text(json.dumps(record["cell"]) + "\n")
    with pytest.raises(ValueError, match="mix"):
        run(tmp_path, real_dev=True, batch_size=1, dev_plan=plan_path)


def test_all_execution_modes_refuse_dataset_output() -> None:
    with pytest.raises(ValueError, match="frozen dataset"):
        run(DATASET / "forbidden-results")


def test_journal_adopts_atomic_result_and_detects_tampering(tmp_path: Path) -> None:
    cell = build_plan(["dev_fixture"], config(), split="dev")[0]
    journal = Journal(tmp_path, "config-a")
    assert journal.begin(cell)
    journal.finish(cell, {"artifact": None, "status": "test_only", "is_simulated": True})
    assert journal.completed(cell)
    assert not journal.begin(cell)
    path = journal.result_path(cell["run_id"])
    original = path.read_bytes()
    path.write_bytes(original.replace(b"test_only", b"test_fake"))
    with pytest.raises(ValueError, match="digest"):
        journal.begin(cell)
    with pytest.raises(ValueError, match="another configuration"):
        Journal(tmp_path, "config-b")


def test_interruption_seals_once_preserves_torn_events(tmp_path: Path) -> None:
    cell = build_plan(["dev_fixture"], config(), split="dev")[0]
    journal = Journal(tmp_path, "config-a")
    assert journal.begin(cell)
    with journal.event_path(cell["run_id"]).open("ab") as stream:
        stream.write(b'{"event":"torn')
    _, torn = read_event_prefix(journal.event_path(cell["run_id"]))
    assert torn
    with pytest.raises(RuntimeError, match="interruption"):
        journal.begin(cell)
    assert journal.recover_interrupted() == 1
    assert journal.recover_interrupted() == 0
    assert journal.verify()[0]["status"] == "INFRA_INTERRUPTED"
    events, torn = read_event_prefix(journal.event_path(cell["run_id"]))
    assert torn and any(e["event"] == "cell_started" for e in events)
    assert any(e["event"] == "interruption_sealed" for e in events)


def test_clean_clone_restores_progress_without_sqlite(tmp_path: Path) -> None:
    cell = build_plan(["dev_fixture"], config(), split="dev")[0]
    original = Journal(tmp_path / "original", "clone-config")
    assert original.begin(cell)
    original.finish(cell, {"artifact": None, "status": "test_only", "is_simulated": True})
    shutil.copytree(original.root / "records", tmp_path / "clone/records")
    shutil.copytree(original.root / "events", tmp_path / "clone/events")
    clone = Journal(tmp_path / "clone", "clone-config")
    assert len(clone.verify()) == 1 and clone.completed(cell)


def test_blank_review_import_preserves_zero_human_provenance() -> None:
    folder = Path(__file__).resolve().parents[2] / "bench/results/stage6b2/adjudication_worksheets"
    result = reconcile(
        [folder / "annotations_template.jsonl"], folder / "private_unblinding_key.json"
    )
    assert result["summary"]["annotated_items"] == 0
    assert result["summary"]["cohens_kappa"] is None
    assert result["unannotated_items"] == 26
    assert not result["primary_scores_modified"]


def test_dev_execution_durable_attempts_and_no_duplicates(tmp_path: Path) -> None:
    cfg = config()
    tasks, docs = inputs("dev")
    ids = [next(t.task_id for t in tasks.values() if t.workflow == w) for w in ("W1", "W2")]
    cell = next(c for c in build_plan(ids, cfg, split="dev") if c["variant"] == "E_keepalive0")
    journal = Journal(tmp_path, "test-config")
    assert execute_cell(cell, cfg, journal, tasks, docs, simulated=True)
    before = journal.event_path(cell["run_id"]).read_bytes()
    assert not execute_cell(cell, cfg, journal, tasks, docs, simulated=True)
    assert journal.event_path(cell["run_id"]).read_bytes() == before
    events, torn = read_event_prefix(journal.event_path(cell["run_id"]))
    assert not torn
    assert any(e["event"] == "checkpoint_committed" for e in events)
    assert all(
        e["request"]["config"]["keep_alive"] == 0
        for e in events
        if e["event"] == "inference_started"
    )


def test_v4_rejects_wrong_query_count_despite_matching_final_amount() -> None:
    truths, docs = load_ground_truth_map(DATASET, "dev"), load_corpus_doc_map(DATASET, "dev")
    fixture = next(
        f
        for f in build_validation_fixtures(DATASET)
        if f.expected_verdict == EvaluationVerdict.PASS and f.artifact.workflow == "W1"
    )
    art = fixture.artifact
    params = dict(art.extracted_parameters)
    params["missed_labs"] = "49"
    wrong = art.model_copy(update={"extracted_parameters": params})
    task = next(r for r in rows(DATASET / "dev/tasks.jsonl") if r["task_id"] == art.task_id)
    old = evaluate_single_run(
        wrong,
        truths[art.task_id],
        docs,
        allowed_doc_ids=task["document_ids"],
        evaluator_version=EVALUATOR_V3_VERSION,
    )
    assert old.verdict == EvaluationVerdict.PASS
    assert (
        evaluate(wrong, truths[art.task_id], docs, task["document_ids"]).verdict
        == EvaluationVerdict.FAIL
    )


def test_degenerate_cluster_bootstrap_does_not_invent_precision() -> None:
    observations = [
        {
            "task_id": f"t{i}",
            "family_id": f"f{i // 3}",
            "variant": v,
            "repeat": repeat,
            "correct": True,
            "unresolved": False,
            "missing": False,
            "outcome": "ANSWER",
            "latency_imputed": False,
            "analysis_latency_ms": 10.0,
            "inference_ms": 8.0,
        }
        for i in range(72)
        for v in ("E", "F")
        for repeat in range(3)
    ]
    result = paired(observations, "E", "F", seed=1, resamples=100)
    assert result["family_clusters"] == 24 and result["task_pairs"] == 72
    assert result["quality_95_ci"] == [0, 0]
    assert result["quality_one_sided_95_lower"] < -0.03
    assert result["non_inferiority"] == "NOT_ESTABLISHED"
    assert not result["primary_endpoint_supported"]


def test_prediction_path_does_not_double_count_escalation_decisions() -> None:
    root = Path(__file__).resolve().parents[2]
    records = rows(next((root / "bench/results/stage6b1").glob("stage6b1_live_dev_runs_*Z.jsonl")))
    trace = next(
        r
        for r in records
        if r["artifact"]["strategy"] == "E" and r["artifact"]["total_escalations"] > 0
    )
    wrapped = {
        **trace,
        "cell": {
            "regime": "P1-A",
            "repeat": 0,
            "task_id": trace["artifact"]["task_id"],
            "variant": "E",
        },
    }
    result = routing([wrapped])
    assert result["prediction_error_actual_minus_predicted_ms"]["P1-A:E:step"]["n"] == 2
