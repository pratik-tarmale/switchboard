"""Independent schedule regressions; no model calls or held-out query activation."""

import json
from collections import Counter
from pathlib import Path

import pytest
from bench.protocol.manifest import FROZEN, base_plan, build_plan, config, rows
from bench.protocol.scheduling import williams
from scripts.audit_schedule import audit


def metadata() -> list[dict[str, str]]:
    return list(json.loads((FROZEN / "schedule_allocation.json").read_text())["tasks"])


def test_williams_even_square_balances_each_directed_pair() -> None:
    design = williams(6)
    assert all(sorted(row) == list(range(6)) for row in design)
    assert all(sorted(row[p] for row in design) == list(range(6)) for p in range(6))
    edges = Counter((a, b) for row in design for a, b in zip(row, row[1:], strict=False))
    assert len(edges) == 30 and set(edges.values()) == {1}


def test_rejected_projection_fails_independent_balance_gate() -> None:
    root = Path(__file__).resolve().parents[2]
    rejected = rows(root / "bench/results/stage6d1/rejected_base_runs.jsonl")
    result = audit(rejected, config(), metadata(), phase="base")
    assert not result["passed"]
    assert result["phases"]["base"]["strata"]["all"]["position_range"] == [39, 156]


def test_corrected_base_passes_all_strata_and_continuous_predecessors() -> None:
    full = rows(FROZEN / "runs.jsonl")
    base = base_plan(full)
    result = audit(base, config(), metadata(), phase="base")
    assert result["passed"], result["errors"]
    assert result["planned"] == 2592 and result["missing"] == result["duplicates"] == 0
    strata = result["phases"]["base"]["strata"]
    assert strata["all"]["position_range"] == [72, 72]
    assert strata["regime=P1-A"]["position_range"] == [36, 36]
    assert strata["regime=P1-B/repeat=2"]["carryover_range"] == [12, 12]
    physical = result["phases"]["base"]["actual_adjacent_predecessor_successor"]
    assert physical["all"]["off_diagonal_range"] == [84, 85]
    assert physical["all"]["diagonal_range"] == [11, 11]
    ids = sorted({r["task_id"] for r in full})
    assert build_plan(ids, config(), split="held_out") == full
    assert build_plan(ids[::-1], config(), split="held_out") == full


def test_incomplete_full_candidate_cannot_pass_on_pooled_counts_alone() -> None:
    root = Path(__file__).resolve().parents[2]
    rejected = rows(root / "bench/results/stage6d1/rejected_control_full_candidate.jsonl")
    result = audit(rejected, config(), metadata())
    assert not result["passed"]
    assert any("Unregistered control pool" in e for e in result["errors"])


def test_a_matching_tag_cannot_activate_an_unvalidated_full_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bench.runner.run_benchmark_v1 import run

    def fake_git(command: list[str], **kwargs: object) -> str | bytes:
        if command[1] == "show":
            return (FROZEN / "freeze_manifest.json").read_bytes()
        return "tag" if command[1] == "cat-file" else "same-experimental-commit"

    monkeypatch.setattr("bench.protocol.manifest.subprocess.check_output", fake_git)
    monkeypatch.setattr("scripts.audit_schedule.audit", lambda *a, **kw: {"passed": False})
    with pytest.raises(PermissionError, match="Full schedule independent audit failed"):
        run(tmp_path / "must-not-be-created", live=True, base_only=True)
    assert not (tmp_path / "must-not-be-created").exists()
