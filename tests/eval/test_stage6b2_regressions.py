"""Synthetic scoring/adjudication regressions; these records are never human evidence."""

from pathlib import Path

import pytest
from bench.eval.blinded import (
    BlindedKeyEntry,
    HumanAnnotationRecord,
    import_human_annotations,
    reconcile_human_annotations,
)
from bench.eval.evaluator import _assess_single_fact, load_ground_truth_map
from bench.eval.schema import EVALUATOR_V2_VERSION, EVALUATOR_V3_VERSION

from switchboard.runtime.w1_workflow import _require_param

ROOT = Path(__file__).resolve().parents[2]


def test_slot_binding_rejects_missing_wrong_and_conflicting_aliases() -> None:
    truth = load_ground_truth_map(ROOT / "bench/datasets/v1.0.0", "dev")
    fact = next(
        f
        for f in truth["dev_w1_att_01_nursing_practicum"].expected_facts
        if f.field == "parameters.base"
    )
    for params in (
        {},
        {"unrelated_base_note": "30"},
        {"base_fee_usd": "20"},
        {"base_fee_usd": "30", "base": "20"},
    ):
        result, _ = _assess_single_fact(
            fact,
            "Policy numbers: 30, 20, 110.",
            params,
            {},
            evaluator_version=EVALUATOR_V3_VERSION,
        )
        assert result != "matched"
    # Historical v2's lexical match stays reproducible, including its limitation.
    assert (
        _assess_single_fact(
            fact, "Policy numbers: 30, 20, 110.", {}, {}, evaluator_version=EVALUATOR_V2_VERSION
        )[0]
        == "matched"
    )
    assert (
        _assess_single_fact(
            fact, "", {"base_fee_usd": "30.00"}, {}, evaluator_version=EVALUATOR_V3_VERSION
        )[0]
        == "matched"
    )


def test_required_parameters_never_default_or_ignore_conflicting_aliases() -> None:
    with pytest.raises(ValueError, match="missing required"):
        _require_param({"unit_count": "3"}, "cap_usd", "cap")
    with pytest.raises(ValueError, match="conflicting aliases"):
        _require_param({"cap_usd": "50", "cap": "55"}, "cap_usd", "cap")


def test_annotation_import_and_independent_reviewer_enforcement(tmp_path: Path) -> None:
    blank = ROOT / "bench/results/stage6b1/adjudication_worksheets/annotations_template.jsonl"
    assert import_human_annotations(blank) == []
    row = HumanAnnotationRecord(
        blind_id="anon_test000001",
        annotator_id="synthetic_reviewer_A",
        rubric_score=1,
        factual_grounding_pass=True,
        reasoning_sound_pass=False,
        semantic_verdict="PARTIAL",
        notes="Synthetic fixture only.",
        timestamp_utc="2026-12-08T00:00:00Z",
    )
    key = BlindedKeyEntry(blind_id=row.blind_id, run_id="synthetic", task_id="synthetic")
    with pytest.raises(ValueError, match="Duplicate reviewer"):
        reconcile_human_annotations(annotations=[row, row], key_entries=[key])
    other = row.model_copy(
        update={"annotator_id": "synthetic_reviewer_B", "factual_grounding_pass": False}
    )
    rec, summary = reconcile_human_annotations(annotations=[row, other], key_entries=[key])
    assert rec[0].final_binary_pass is None
    assert summary["unresolved_conflicts"] == 1
    path = tmp_path / "reviews.jsonl"
    path.write_text(row.model_dump_json() + "\n", encoding="utf-8")
    assert import_human_annotations(path) == [row]
    with pytest.raises(ValueError, match="rubric score"):
        HumanAnnotationRecord.model_validate({**row.model_dump(), "rubric_score": 2})
