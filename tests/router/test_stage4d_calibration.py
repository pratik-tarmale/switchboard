"""Stage 4D deterministic offline tests for dev-only calibration & E/F fairness."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from bench.dev_calibration.dataset import build_dev_calibration_tasks
from bench.runner.run_stage4d_live_eval import compute_stage4d_aggregates
from pydantic import ValidationError
from tests.router.test_strategy_e_adaptive import (
    W1_ANSWERABLE_QUERY,
    _w1_draft_valid,
    _w1_extract_valid,
)

from switchboard.cli import main as cli_main
from switchboard.contracts import ModelTier, TaskTerminalOutcome
from switchboard.executors import MockExecutor, build_dev_corpus
from switchboard.executors.mock import MockResponseSpec
from switchboard.executors.retrieval import DeterministicBM25Retriever, RetrievalToolRunner
from switchboard.planner import (
    StepInputPayload,
    StepKind,
    WorkflowKind,
    build_w1_workflow,
    build_w2_workflow,
)
from switchboard.router import (
    DevCalibrationArtifact,
    DevCalibrationEpisode,
    StepComplexity,
    build_dev_calibration_artifact,
    load_quality_calibrations,
)


def _sample_episode(**overrides: object) -> DevCalibrationEpisode:
    payload: dict[str, object] = {
        "task_id": "dev_w1_att_01_nursing_practicum",
        "doc_family": "nursing_practicum",
        "split": "dev",
        "workflow_kind": WorkflowKind.W1,
        "step_id": "extract_thresholds",
        "step_kind": StepKind.LLM_EXTRACT,
        "complexity": StepComplexity.COMPLEX,
        "tier": ModelTier.SMALL,
        "after_small_failure": False,
        "prompt_tokens": 900,
        "output_token_cap": 192,
        "evidence_count": 2,
        "schema_field_count": 2,
        "succeeded": True,
        "eligible_failure": False,
        "failure_category": None,
        "terminal_outcome": TaskTerminalOutcome.ANSWER,
        "measured_latency_ms": 210.0,
    }
    payload.update(overrides)
    return DevCalibrationEpisode.model_validate(payload)


def test_dev_calibration_rejects_heldout_and_duplicate_repeated_runs() -> None:
    # Held-out split rejected explicitly.
    with pytest.raises(ValidationError, match="held_out"):
        _sample_episode(split="held_out")

    # Held-out markers inside IDs or doc families rejected.
    with pytest.raises(ValidationError, match="held-out"):
        _sample_episode(doc_family="bench_test_family_1")

    # Repeated run of the same (task_id, step_id, tier, after_small_failure) rejected.
    ep1 = _sample_episode()
    with pytest.raises(ValueError, match="Duplicate task/step episode"):
        build_dev_calibration_artifact(
            [ep1, ep1],
            corpus_id="dev_cal_test",
            corpus_hash="a" * 64,
            created_utc="2026-12-07T00:00:00Z",
            source_episodes_path="bench/results/test.jsonl",
        )


def test_dev_calibration_dataset_disjoint_from_smoke_corpus_and_retrieves_cleanly() -> None:
    dev_cal_tasks = build_dev_calibration_tasks()
    assert len(dev_cal_tasks) == 36
    assert sum(1 for t in dev_cal_tasks if t.workflow_kind == WorkflowKind.W1) == 18
    assert sum(1 for t in dev_cal_tasks if t.workflow_kind == WorkflowKind.W2) == 18
    assert all(t.split == "dev" for t in dev_cal_tasks)

    smoke_doc_ids = {d.doc_id for d in build_dev_corpus().documents}
    w1_wf = build_w1_workflow()
    w2_wf = build_w2_workflow()
    for task in dev_cal_tasks:
        for doc in task.corpus.documents:
            assert doc.doc_id not in smoke_doc_ids
        ret_step = (
            w1_wf.step_by_id("retrieve_policy")
            if task.workflow_kind == WorkflowKind.W1
            else w2_wf.step_by_id("retrieve_passages")
        )
        out = RetrievalToolRunner(DeterministicBM25Retriever(task.corpus), top_k=2).run_step(
            ret_step,
            StepInputPayload(
                run_id="check",
                workflow_kind=task.workflow_kind,
                step_id=ret_step.step_id,
                step_kind=ret_step.kind,
                attempt_number=1,
                query=task.query,
            ),
        )
        assert not out.evidence_missing
        assert len(out.data["hits"]) == 2


def test_dev_calibration_artifact_uncertainty_and_cli_sharing(tmp_path: Path) -> None:
    # With n=18 (within D6 48-task budget), 18/18 yields L=0.824 (>=0.8 for step E),
    # while 2-step union bound = 0.648 (<0.8), causing conservative ABSTAIN under F.
    ep18 = [
        ep
        for idx in range(1, 19)
        for ep in (
            _sample_episode(
                task_id=f"dev_w1_n18_{idx:02d}",
                doc_family=f"fam18_{idx}",
                tier=ModelTier.LARGE,
                evidence_count=3,
                succeeded=True,
                prompt_tokens=1100,
            ),
            _sample_episode(
                task_id=f"dev_w1_n18_{idx:02d}",
                doc_family=f"fam18_{idx}",
                step_id="draft_letter",
                step_kind=StepKind.LLM_DRAFT,
                schema_field_count=3,
                tier=ModelTier.LARGE,
                evidence_count=3,
                succeeded=True,
                prompt_tokens=1300,
            ),
        )
    ]
    art18 = build_dev_calibration_artifact(
        ep18,
        corpus_id="dev_cal_n18",
        corpus_hash="c" * 64,
        created_utc="2026-12-07T00:00:00Z",
        source_episodes_path="bench/results/test18.jsonl",
    )
    assert all(s.meets_quality_threshold for s in art18.uncertainty_summaries)
    cal18_path = tmp_path / "dev_cal18.json"
    cal18_path.write_text(art18.model_dump_json(indent=2), encoding="utf-8")
    out_f18 = io.StringIO()
    cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            W1_ANSWERABLE_QUERY,
            "--strategy",
            "F",
            "--calibration-json",
            str(cal18_path),
            "--mock",
        ],
        stdout=out_f18,
    )
    assert json.loads(out_f18.getvalue())["terminal_outcome"] == "ABSTAIN"

    # With synthetic n=40 where SMALL passes 40/40 on extract and 12/40 on draft, plus 40/40 LARGE
    # (L=0.912 -> 2-step union=0.825>=0.80), E runs [small, large] and F runs [large, large].
    episodes: list[DevCalibrationEpisode] = []
    for idx in range(1, 41):
        tid = f"dev_w1_att_{idx:02d}_fam{idx}"
        fam = f"fam{idx}"
        episodes.append(
            _sample_episode(
                task_id=tid,
                doc_family=fam,
                tier=ModelTier.SMALL,
                evidence_count=3,
                succeeded=True,
                prompt_tokens=1100,
            )
        )
        episodes.append(
            _sample_episode(
                task_id=tid,
                doc_family=fam,
                tier=ModelTier.LARGE,
                evidence_count=3,
                succeeded=True,
                prompt_tokens=1100,
            )
        )
        draft_ok = idx <= 12
        episodes.append(
            _sample_episode(
                task_id=tid,
                doc_family=fam,
                step_id="draft_letter",
                step_kind=StepKind.LLM_DRAFT,
                schema_field_count=3,
                tier=ModelTier.SMALL,
                evidence_count=3,
                succeeded=draft_ok,
                eligible_failure=not draft_ok,
                failure_category=None if draft_ok else "arithmetic_mismatch",
                prompt_tokens=1300,
            )
        )
        episodes.append(
            _sample_episode(
                task_id=tid,
                doc_family=fam,
                step_id="draft_letter",
                step_kind=StepKind.LLM_DRAFT,
                schema_field_count=3,
                tier=ModelTier.LARGE,
                evidence_count=3,
                succeeded=True,
                prompt_tokens=1300,
            )
        )

    artifact = build_dev_calibration_artifact(
        episodes,
        corpus_id="dev_cal_v1",
        corpus_hash="b" * 64,
        created_utc="2026-12-07T00:00:00Z",
        source_episodes_path="bench/results/test.jsonl",
    )
    assert artifact.distinct_task_count == 40
    assert artifact.quality_threshold_policy == 0.8
    assert "Measured inputs:" in artifact.distinction_note
    assert "Policy assumptions:" in artifact.distinction_note

    cal_path = tmp_path / "dev_cal.json"
    cal_path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")
    loaded = load_quality_calibrations(cal_path)
    assert len(loaded) == len(artifact.quality_calibrations)

    # Share exact artifact across E (--max-escalations 0) and F via CLI.
    mock_exec = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(output_text=_w1_extract_valid()),
            "draft_letter": MockResponseSpec(output_text=_w1_draft_valid()),
        }
    )
    out_e = io.StringIO()
    code_e = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            W1_ANSWERABLE_QUERY,
            "--strategy",
            "E",
            "--max-escalations",
            "0",
            "--regime",
            "P1-B",
            "--calibration-json",
            str(cal_path),
            "--expected-amount",
            "55.00",
        ],
        executor_override=mock_exec,
        stdout=out_e,
    )
    assert code_e == 0
    sum_e = json.loads(out_e.getvalue())
    assert [d["selected_tier"] for d in sum_e["routing_decisions"]] == ["small", "large"]

    out_f = io.StringIO()
    code_f = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            W1_ANSWERABLE_QUERY,
            "--strategy",
            "F",
            "--regime",
            "P1-B",
            "--calibration-json",
            str(cal_path),
            "--expected-amount",
            "55.00",
        ],
        executor_override=mock_exec,
        stdout=out_f,
    )
    assert code_f == 0
    sum_f = json.loads(out_f.getvalue())
    assert [d["selected_tier"] for d in sum_f["routing_decisions"]] == ["large", "large"]

    # Reject non-dev calibration artifact JSON at load time.
    bad_art = json.loads(artifact.model_dump_json())
    bad_art["split"] = "held_out"
    bad_path = tmp_path / "bad_heldout.json"
    bad_path.write_text(json.dumps(bad_art), encoding="utf-8")
    with pytest.raises(ValidationError):
        DevCalibrationArtifact.model_validate(bad_art)
    with pytest.raises(ValidationError):
        load_quality_calibrations(bad_path)

    # Verify independent Stage 4D aggregate recomputation.
    agg = compute_stage4d_aggregates(
        [
            {
                **sum_e,
                "regime": "P1-B",
                "strategy_label": "E_noesc",
                "task_correct": True,
                "predicted_expected_ms": 2000.0,
            }
        ]
    )
    assert agg["P1-B:E_noesc"]["routing_diversity_present"] is True
