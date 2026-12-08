"""Re-score preserved development evidence offline; never invoke a model."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from bench.runner.run_stage3c_live_eval import _check_post_run_correctness, compute_aggregates

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "bench/results"
RAW = RESULTS / "stage3c_routing_live_20261206T100340Z.jsonl"
SUMMARY = RESULTS / "stage3c_routing_summary_20261206T100340Z.json"


def main() -> None:
    records = [json.loads(line) for line in RAW.read_text(encoding="utf-8").splitlines()]
    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    assert len(records) == 32 and summary["runs"] == records
    assert compute_aggregates(records) == summary["by_regime_strategy"]
    expected = {
        (regime, strategy, task)
        for regime in ("P1-A", "P1-B")
        for strategy in "ABCD"
        for task in ("w1_attendance", "w1_tuition_refund", "w2_library", "w2_compute_lab")
    }
    assert {(r["regime"], r["routing_strategy"], r["task_key"]) for r in records} == expected
    for task in {r["task_key"] for r in records}:
        matched = [r for r in records if r["task_key"] == task]
        assert len({r["plan_hash"] for r in matched}) == 1
        assert len({r["corpus_hash"] for r in matched}) == 1
    labels: dict[str, dict[str, Any]] = {
        "w1_attendance": {"workflow": "W1", "expected_amount": "55.00"},
        "w1_tuition_refund": {"workflow": "W1", "expected_amount": "1750.00"},
        "w2_library": {"workflow": "W2", "expected_numbers": ("6", "14")},
        "w2_compute_lab": {"workflow": "W2", "expected_numbers": ("4", "30")},
    }
    changes = []
    for rec in records:
        correct, detail = _check_post_run_correctness(labels[rec["task_key"]], rec)
        if correct != rec["task_correct"]:
            changes.append(rec["run_id"])
        rec["task_correct"] = correct
        rec["correctness_detail"] = detail
    assert len(changes) == 4
    manifest = {
        str(p.relative_to(ROOT)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(RESULTS.iterdir())
        if p.suffix in {".json", ".jsonl"} and "corrected" not in p.name
    }
    manifest["specs/Switchboard_v3_Build_Spec.pdf"] = hashlib.sha256(
        (ROOT / "specs/Switchboard_v3_Build_Spec.pdf").read_bytes()
    ).hexdigest()
    payload = {
        "evidence_status": "offline_corrected_development_scoring_not_new_measurements",
        "source_sha256": {
            p.name: manifest[str(p.relative_to(ROOT)).replace("\\", "/")] for p in (RAW, SUMMARY)
        },
        "changed_run_ids": changes,
        "by_regime_strategy": compute_aggregates(records),
        "runs": records,
        "limitations": "Deterministic numeric/citation checks; no human semantic rubric.",
    }
    for name, value in (
        ("stage3c_corrected_scoring_v1.json", payload),
        ("historical_evidence_sha256_stage3c.json", manifest),
    ):
        with (RESULTS / name).open("x", encoding="utf-8") as fh:
            json.dump(value, fh, indent=2, sort_keys=True)
            fh.write("\n")
    print(f"PASS: 32 matched records; original aggregates exact; {len(changes)} corrected scores")


if __name__ == "__main__":
    main()
