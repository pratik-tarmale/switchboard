"""Tests for standalone Stage 6B independent evaluator, blinded export, and isolation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from bench.dataset.loader import load_runtime_inputs
from bench.eval.blinded import (
    BlindedKeyEntry,
    HumanAnnotationRecord,
    export_blinded_bundle,
    reconcile_human_annotations,
)
from bench.eval.evaluator import (
    evaluate_batch,
    evaluate_single_run,
    load_corpus_doc_map,
    load_ground_truth_map,
)
from bench.eval.fixtures import build_validation_fixtures, run_evaluator_fixture_validation
from bench.eval.schema import EvaluationVerdict

REPO = Path(__file__).resolve().parents[2]
DATASET = REPO / "bench/datasets/v1.0.0"


def test_runtime_source_has_zero_ground_truth_or_evaluator_imports() -> None:
    strictly_forbidden = (
        "bench.eval",
        "bench.dataset",
        "ground_truth",
        "expected_terminal",
        "held_out/tasks",
        "held_out/corpus",
    )
    routing_and_prompt_forbidden = (*strictly_forbidden, "expected_amount", "difficulty")
    for py_file in (REPO / "src/switchboard").rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        for token in strictly_forbidden:
            assert token not in text, f"Leakage risk token {token!r} found in {py_file}"
        rel = py_file.relative_to(REPO / "src/switchboard").as_posix()
        if rel not in {"cli.py", "runtime/pipeline.py"}:
            for token in routing_and_prompt_forbidden:
                assert token not in text, f"Routing/prompt leakage token {token!r} in {rel}"


def test_held_out_ground_truth_and_eval_blocked_by_default() -> None:
    with pytest.raises(PermissionError):
        load_ground_truth_map(DATASET, "held_out")
    with pytest.raises(PermissionError):
        load_corpus_doc_map(DATASET, "held_out")


def test_all_32_validation_fixtures_and_reconciled_metrics() -> None:
    records, stats = run_evaluator_fixture_validation(DATASET)
    assert stats.total_fixtures == 32
    assert stats.resolved_fixtures == 30
    assert stats.unresolved_fixtures == 2
    assert stats.unresolved_on_pass_or_fail == 0
    # Reconciled resolved-only metrics (N=30: 8 PASS + 22 FAIL, excluding 2 UNRESOLVED)
    assert stats.resolved_only.total_count == 30
    assert stats.resolved_only.tp == 8 and stats.resolved_only.tn == 22
    assert stats.resolved_only.fp == 0 and stats.resolved_only.fn == 0
    assert stats.resolved_only.precision == 1.0 and stats.resolved_only.recall == 1.0
    # Reconciled strict-binary metrics (N=32: UNRESOLVED treated conservative False)
    assert stats.strict_binary.total_count == 32
    assert stats.strict_binary.tp == 8 and stats.strict_binary.tn == 24
    assert stats.strict_binary.fp == 0 and stats.strict_binary.fn == 0
    assert stats.misclassifications == ()
    assert len(records) == 32
    # Check swapped-attribution, wrong-entity, exception-inversion, and ambiguous fixes
    by_id = {r["fixture_id"]: r for r in records}
    assert by_id["fix_24_boundary_swapped_numeric_attribution"]["observed_verdict"] == "FAIL"
    assert by_id["fix_25_swapped_w2_entities"]["observed_verdict"] == "FAIL"
    assert by_id["fix_26_wrong_entity_distractor"]["observed_verdict"] == "FAIL"
    assert by_id["fix_27_exception_inverted"]["observed_verdict"] == "FAIL"
    assert by_id["fix_28_negation_uncapped"]["observed_verdict"] == "FAIL"
    assert by_id["fix_29_cross_section_contradiction"]["observed_verdict"] == "FAIL"
    assert by_id["fix_30_wrong_units_km"]["observed_verdict"] == "FAIL"
    assert by_id["fix_31_ambiguous_bare_values_unresolved"]["observed_verdict"] == "UNRESOLVED"
    assert by_id["fix_32_w1_swapped_param_slots"]["observed_verdict"] == "FAIL"


def test_comma_grouped_numbers_in_runtime_validator() -> None:
    import switchboard.runtime  # noqa: F401
    from switchboard.validators.workflow_validators import extract_normalized_decimals

    parsed = extract_normalized_decimals("Total approved net refund is $1,160.00 USD.")
    assert parsed == {extract_normalized_decimals("1160.00").pop()}
    assert extract_normalized_decimals("1,999.00") != parsed


def test_evaluate_batch_rejects_cross_task_citation(tmp_path: Path) -> None:
    fixtures = build_validation_fixtures(DATASET)
    tasks, _ = load_runtime_inputs("dev", root=DATASET)
    doc_ids = {t.task_id: t.document_ids for t in tasks}
    gt = load_ground_truth_map(DATASET, "dev")
    docs = load_corpus_doc_map(DATASET, "dev")

    art = fixtures[0].artifact.model_copy(
        update={"cited_ids": ("dev_w2_shuttle_pass_v1#dev_w2_shuttle_pass_v1_p0",)}
    )
    res = evaluate_single_run(art, gt[art.task_id], docs, allowed_doc_ids=doc_ids[art.task_id])
    assert res.verdict == EvaluationVerdict.FAIL
    assert not res.task_correct

    batch_results, batch_summary = evaluate_batch(
        [fx.artifact for fx in fixtures[:4]], gt, docs, task_doc_ids=doc_ids
    )
    assert len(batch_results) == 4
    assert batch_summary["pass_count"] == 4


def test_blinded_export_strips_leaky_metadata_and_reconciles_conflicts(tmp_path: Path) -> None:
    fixtures = build_validation_fixtures(DATASET)
    tasks, _ = load_runtime_inputs("dev", root=DATASET)
    doc_ids = {t.task_id: t.document_ids for t in tasks}
    gt = load_ground_truth_map(DATASET, "dev")
    docs = load_corpus_doc_map(DATASET, "dev")

    artifacts = [
        fx.artifact.model_copy(update={"strategy": "E", "regime": "P1-A", "model_tier": "small"})
        for fx in fixtures[:3]
    ]
    evals, _ = evaluate_batch(artifacts, gt, docs, task_doc_ids=doc_ids)

    bundle = export_blinded_bundle(
        artifacts=artifacts,
        evaluations=evals,
        corpus_docs=docs,
        task_doc_ids=doc_ids,
        output_dir=tmp_path / "blind",
    )
    assert bundle["exported_count"] == 3
    blind_lines = Path(bundle["blinded_items_path"]).read_text(encoding="utf-8").splitlines()
    raw_items = [json.loads(line) for line in blind_lines]
    # Sorted by blind_id and devoid of strategy/tier/latency/task_id leakage
    assert [it["blind_id"] for it in raw_items] == sorted(it["blind_id"] for it in raw_items)
    for item in raw_items:
        dumped = json.dumps(item)
        for hidden in ("strategy", "model_tier", "latency", "task_id", "run_id", "regime", "P1-A"):
            assert hidden not in dumped
    worksheet_text = Path(bundle["worksheet_path"]).read_text(encoding="utf-8")
    for hidden in ("model_tier", "P1-A", "fix_01"):
        assert hidden not in worksheet_text
    template_lines = (
        Path(bundle["annotations_template_path"]).read_text(encoding="utf-8").splitlines()
    )
    assert len(template_lines) == 3
    for line in template_lines:
        tpl = json.loads(line)
        assert tpl["annotator_id"] is None
        assert tpl["rubric_score"] is None
        assert tpl["semantic_verdict"] is None

    keys = [
        BlindedKeyEntry.model_validate(entry)
        for entry in json.loads(Path(bundle["private_key_path"]).read_text(encoding="utf-8"))
    ]
    b0, b1 = keys[0].blind_id, keys[1].blind_id
    annotations = [
        HumanAnnotationRecord(
            blind_id=b0,
            annotator_id="rev_a",
            rubric_score=2,
            factual_grounding_pass=True,
            reasoning_sound_pass=True,
            semantic_verdict="PASS",
            notes="Exact verified match.",
            timestamp_utc="2026-12-08T00:00:00Z",
        ),
        HumanAnnotationRecord(
            blind_id=b0,
            annotator_id="rev_b",
            rubric_score=2,
            factual_grounding_pass=True,
            reasoning_sound_pass=True,
            semantic_verdict="PASS",
            notes="Verified agreement.",
            timestamp_utc="2026-12-08T00:01:00Z",
        ),
        HumanAnnotationRecord(
            blind_id=b1,
            annotator_id="rev_a",
            rubric_score=1,
            factual_grounding_pass=True,
            reasoning_sound_pass=False,
            semantic_verdict="PARTIAL",
            notes="Secondary omission.",
            timestamp_utc="2026-12-08T00:02:00Z",
        ),
        HumanAnnotationRecord(
            blind_id=b1,
            annotator_id="rev_b",
            rubric_score=2,
            factual_grounding_pass=True,
            reasoning_sound_pass=True,
            semantic_verdict="PASS",
            notes="Acceptable paraphrase.",
            timestamp_utc="2026-12-08T00:03:00Z",
        ),
    ]
    reconciled, summary = reconcile_human_annotations(annotations=annotations, key_entries=keys)
    assert summary["dual_annotated_items"] == 2
    assert summary["raw_agreement_rate"] == 0.5
    assert summary["unresolved_conflicts"] == 1
    by_id = {r.blind_id: r for r in reconciled}
    assert by_id[b0].status == "AGREED" and by_id[b0].final_binary_pass is True
    assert by_id[b1].status == "CONFLICT_NEEDS_ADJUDICATION"
    assert by_id[b1].final_binary_pass is None


def test_versioned_v1_fixture_reproduction_and_template_adjudication_roundtrip(
    tmp_path: Path,
) -> None:
    """Verify exact Stage 6B v1 historical reproduction and blank template -> kappa import."""
    from bench.eval.fixtures import run_evaluator_fixture_validation_v1
    from bench.eval.schema import EVALUATOR_V1_VERSION

    records_v1, stats_v1 = run_evaluator_fixture_validation_v1(DATASET)
    assert len(records_v1) == 24
    assert stats_v1.total_fixtures == 24
    assert stats_v1.resolved_fixtures == 23
    assert stats_v1.fp == 1
    assert stats_v1.f1 == 0.9412

    fixtures = build_validation_fixtures(DATASET)
    tasks, _ = load_runtime_inputs("dev", root=DATASET)
    doc_ids = {t.task_id: t.document_ids for t in tasks}
    gt = load_ground_truth_map(DATASET, "dev")
    docs = load_corpus_doc_map(DATASET, "dev")
    v1_evals, _ = evaluate_batch(
        [fx.artifact for fx in fixtures[:3]],
        gt,
        docs,
        task_doc_ids=doc_ids,
        evaluator_version=EVALUATOR_V1_VERSION,
    )
    assert all(ev.evaluator_version == EVALUATOR_V1_VERSION for ev in v1_evals)

    # Verify blank template export -> simulated human import -> exact kappa reconciliation
    bundle = export_blinded_bundle(
        artifacts=[fx.artifact for fx in fixtures[:2]],
        evaluations=v1_evals[:2],
        corpus_docs=docs,
        task_doc_ids=doc_ids,
        output_dir=tmp_path / "ws_roundtrip",
    )
    tpl_rows = [
        json.loads(line)
        for line in Path(bundle["annotations_template_path"])
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert len(tpl_rows) == 2
    keys = [
        BlindedKeyEntry.model_validate(entry)
        for entry in json.loads(Path(bundle["private_key_path"]).read_text(encoding="utf-8"))
    ]
    simulated = []
    for reviewer in ("human_r1", "human_r2"):
        for row in tpl_rows:
            simulated.append(
                HumanAnnotationRecord(
                    blind_id=row["blind_id"],
                    annotator_id=reviewer,
                    rubric_score=2,
                    factual_grounding_pass=True,
                    reasoning_sound_pass=True,
                    semantic_verdict="PASS",
                    notes="Verified against passage.",
                    timestamp_utc="2026-12-08T14:00:00Z",
                )
            )
    rec, summary = reconcile_human_annotations(annotations=simulated, key_entries=keys)
    assert len(rec) == 2
    assert summary["dual_annotated_items"] == 2
    assert summary["raw_agreement_rate"] == 1.0
    # All synthetic labels have one class; expected agreement is 1, so kappa is undefined.
    assert summary["raw_agreement_rate"] == 1.0
    assert summary["cohens_kappa"] is None
