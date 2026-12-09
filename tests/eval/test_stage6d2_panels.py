"""Panel comparability and finite balance proofs; synthetic data, never model scores."""

import json
from pathlib import Path

import pytest
from bench.protocol.analysis import paired
from bench.protocol.manifest import FROZEN, base_plan, build_plan, config, rows, sha
from scripts.audit_schedule import audit
from scripts.classify_schedule_failures import classify
from scripts.prove_panel_balance import prove


def test_accepted_base_bytes_and_identity_are_unchanged() -> None:
    assert (
        sha(FROZEN / "base_runs.jsonl")
        == "49ed77836ab66f148341af5f400792860753f0065cabaa558646523c9ebdfa3b"
    )
    assert base_plan(rows(FROZEN / "runs.jsonl")) == rows(FROZEN / "base_runs.jsonl")


def test_all_panels_independently_balance_and_preserve_old_cells() -> None:
    plan = rows(FROZEN / "runs.jsonl")
    allocation = json.loads((FROZEN / "schedule_allocation.json").read_text())
    result = audit(plan, config(), allocation["tasks"])
    assert result["passed"], result["errors"]
    assert result["planned"] == result["observed"] == 6480
    expected = {"base": 2592, "no_escalation": 864, "ablations": 1296, "retention": 1728}
    for panel, count in expected.items():
        cells = [r for r in plan if r.get("panel_id", "base") == panel]
        assert len(cells) == count
        assert len(result["panels"][panel]["strata"]) == 348
    root = Path(__file__).resolve().parents[2]
    rejected = rows(root / "bench/results/stage6d2/rejected_full_runs.jsonl")
    assert {r["run_id"] for r in rejected} <= {r["run_id"] for r in plan}
    anchors = [r for r in plan if r["phase"] == "controls" and r["variant"] in ("E", "F")]
    assert len(anchors) == len({r["run_id"] for r in anchors}) == 1728
    assert build_plan(allocation["held_out_ids"][::-1], config(), split="held_out") == plan


def test_all_297_rejections_are_independently_classified() -> None:
    result = classify()
    assert result["failed_checks"] == result["position_defective_checks"] == 297
    assert result["gated_predecessor_defective_checks"] == 0


def test_odd_three_arm_minimum_is_proved_not_waived() -> None:
    assert prove(3)["optimal_predecessor_bounds"] == [0, 2]
    assert prove(9)["optimal_predecessor_bounds"] == [2, 4]
    for blocks in (3, 9):
        assert prove(blocks)["minimum_max_predecessor_deviation"] == 1


def test_paired_comparison_cancels_panel_offset_but_rejects_panel_pooling() -> None:
    def observation(variant: str, latency: float, panel: str) -> dict[str, object]:
        return dict(
            task_id="synthetic",
            family_id="family",
            repeat=0,
            variant=variant,
            panel_id=panel,
            correct=True,
            latency_imputed=False,
            missing=False,
            unresolved=False,
            outcome="ANSWER",
            inference_ms=latency,
            analysis_latency_ms=latency,
        )

    first = [observation("E", 100.0, "ablations"), observation("E_minus_budget", 80.0, "ablations")]
    second = [
        observation("E", 50100.0, "ablations"),
        observation("E_minus_budget", 50080.0, "ablations"),
    ]
    a = paired(first, "E", "E_minus_budget", seed=1, resamples=20)
    b = paired(second, "E", "E_minus_budget", seed=1, resamples=20)
    assert a["latency_delta_ms"] == b["latency_delta_ms"] == 20.0
    with pytest.raises(ValueError, match="different execution panels"):
        paired(
            [observation("E", 100.0, "base"), first[1]], "E", "E_minus_budget", seed=1, resamples=20
        )


def test_mock_control_namespace_scoring_cannot_pool_references(tmp_path: Path) -> None:
    from bench.protocol.recompute import recompute
    from bench.runner.run_benchmark_v1 import run

    result = run(tmp_path / "raw", controls_after_review=True)
    assert result["new"] == 108
    analysis = recompute(
        tmp_path / "raw", held_out=False, controls_only=True, review_output=tmp_path / "review"
    )
    assert analysis["completed"] == analysis["planned"] == 108
    assert all(not r.get("confirmatory_primary_scope", False) for r in analysis["pairs"].values())
    assert all(
        k.startswith(("no_escalation:", "ablations:", "retention:")) for k in analysis["cells"]
    )
    assert len(analysis["retention_within_panel_contrasts"]) == 12
