"""Recompute Stage 6B.2 from raw records, independently aggregate metrics; no inference."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import random
import subprocess
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from bench.eval.blinded import (  # noqa: E402
    BlindedKeyEntry,
    export_blinded_bundle,
    import_human_annotations,
    reconcile_human_annotations,
)
from bench.eval.evaluator import (  # noqa: E402
    evaluate_batch,
    load_corpus_doc_map,
    load_ground_truth_map,
)
from bench.eval.fixtures import run_evaluator_fixture_validation  # noqa: E402
from bench.eval.schema import (  # noqa: E402
    EVALUATOR_V2_VERSION,
    EVALUATOR_V3_VERSION,
    BenchmarkRunArtifact,
    EvaluatedTaskResult,
)
from bench.eval.statistics import build_statistical_readiness_report  # noqa: E402
from bench.runner.benchmark_adapter import BenchmarkTaskAdapter  # noqa: E402

OUT = ROOT / "bench/results/stage6b2"
DATASET = ROOT / "bench/datasets/v1.0.0"


def read_rows(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def verify_full_operand_audit() -> None:
    """Independently check every named passage/query operand, including capped answers."""
    truths = {r["task_id"]: r for r in read_rows(DATASET / "ground_truth/dev.jsonl")}
    slots = {
        "base": ("base_fee_usd", "base"),
        "unit": (
            "per_lab_fee_usd",
            "per_unit_fee_usd",
            "per_session_fee_usd",
            "unit_fee_usd",
            "unit",
        ),
        "cap": ("cap_usd", "cap"),
        "rate": ("refund_percent", "rate", "percent"),
        "fee": ("admin_deduction_usd", "deduction_usd", "fee"),
        "paid": ("tuition_paid_usd", "gross_amount_usd", "base_amount"),
        "n": (
            "missed_labs",
            "unit_count",
            "sessions",
            "supervised_sessions",
            "session_count",
            "units",
            "hours",
            "count",
            "n",
        ),
    }
    results: dict[str, Any] = {}
    for stage, pattern in (
        ("stage6b", "stage6b_live_dev_runs_*Z.jsonl"),
        ("stage6b1", "stage6b1_live_dev_runs_*Z.jsonl"),
        ("stage6b2", "live_dev_runs.jsonl"),
    ):
        checked = 0
        issues = []
        for trace in read_rows(next((ROOT / "bench/results" / stage).glob(pattern))):
            art = trace["artifact"]
            if art["workflow"] != "W1" or art["terminal_outcome"] != "ANSWER":
                continue
            checked += 1
            bad = []
            params = art["extracted_parameters"]
            for operand in truths[art["task_id"]]["calculation"]["operands"]:
                values = [Decimal(params[k]) for k in slots[operand["name"]] if k in params]
                if not values or any(v != Decimal(operand["value"]) for v in values):
                    bad.append(
                        {
                            "operand": operand["name"],
                            "expected": operand["value"],
                            "observed": [str(v) for v in values],
                        }
                    )
            if bad:
                issues.append({"run_id": art["run_id"], "task_id": art["task_id"], "issues": bad})
        results[stage] = {"answered_w1_checked": checked, "issues": issues}
    assert results == json.loads((OUT / "recovery/full_operand_binding_audit.json").read_text())
    assert all(not r["issues"] for r in results.values()), "Operand audit needs reconciliation"


def latency(values: list[float]) -> dict[str, Any]:
    vals = sorted(values)

    def percentile(p: float) -> float | None:
        if not vals:
            return None
        pos = (len(vals) - 1) * p
        low, high = math.floor(pos), math.ceil(pos)
        return vals[low] + (vals[high] - vals[low]) * (pos - low)

    return {
        "n": len(vals),
        "mean_ms": mean(vals) if vals else None,
        "p50_ms": percentile(0.5),
        "p95_ms": percentile(0.95),
    }


def paired_bootstrap(deltas: dict[str, list[float]]) -> dict[str, Any]:
    """Equal-weight family means; exploratory percentile cluster bootstrap (seed fixed)."""
    vals = [mean(v) for _, v in sorted(deltas.items())]
    rng = random.Random(628)
    draws = sorted(mean(rng.choices(vals, k=len(vals))) for _ in range(10000))
    return {
        "clusters": len(vals),
        "equal_family_mean": mean(vals),
        "bootstrap_95_ci": [draws[249], draws[9749]],
        "resamples": 10000,
        "status": "EXPLORATORY_UNDERPOWERED",
        "seed": 628,
    }


def recompute() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    criteria = json.loads((OUT / "pre_experiment_criteria.json").read_text())
    assert hashlib.sha256((DATASET / "SHA256SUMS.json").read_bytes()).hexdigest() == (
        "834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212"
    )
    for name, digest in json.loads(
        (OUT / "recovery/initial_evidence_hashes.json").read_text()
    ).items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    for name, digest in criteria["source_sha256"].items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            # Later stages may extend runtime types. Verify the actual measured
            # source from the preserved Stage 6B.2 commit, not an evolving checkout.
            captured = subprocess.check_output(
                ["git", "show", "585d12693dfcf7ad28ceb9963c86831ed286aec7:" + name], cwd=ROOT
            )
            lf = captured.replace(b"\r\n", b"\n")
            assert digest in {
                hashlib.sha256(v).hexdigest() for v in (captured, lf, lf.replace(b"\n", b"\r\n"))
            }, name
    traces = read_rows(OUT / "live_dev_runs.jsonl")
    artifacts = [
        BenchmarkRunArtifact.model_validate_json(json.dumps(r["artifact"])) for r in traces
    ]
    expected = set(
        itertools.product(criteria["regimes"], criteria["strategies"], criteria["tasks"])
    )
    observed = [(a.regime, a.strategy, a.task_id) for a in artifacts]
    assert len(observed) == len(set(observed)) == 120 and set(observed) == expected
    assert all(a.split == "dev" for a in artifacts)
    assert len({a.run_id for a in artifacts}) == 120
    for task in criteria["tasks"]:
        matched_traces = [t for t in traces if t["artifact"]["task_id"] == task]
        assert len({t["artifact"]["query"] for t in matched_traces}) == 1
        assert len({t["corpus_hash"] for t in matched_traces}) == 1
        assert len({t["runtime_summary"]["plan_hash"] for t in matched_traces}) == 1
        assert all(t["top_k"] == 4 for t in matched_traces)
    assert all(not t["cold_start_setup"]["after_resident"] for t in traces)
    for trace in traces:
        art, summary = trace["artifact"], trace["runtime_summary"]
        attempts = [a for s in summary["steps"].values() for a in s.get("attempts", [])]
        inference = [a["inference"] for a in attempts if a.get("inference")]
        assert art["prompt_tokens"] == sum(i.get("prompt_eval_count") or 0 for i in inference)
        assert art["eval_tokens"] == sum(i.get("eval_count") or 0 for i in inference)
        assert art["total_attempts"] == len(attempts)
        assert art["eviction_count"] == sum(len(i.get("evicted_model_tags", [])) for i in inference)
        assert art["cold_load_count"] == sum(
            i["residency_before"] == "not_resident" and i["status"] == "succeeded"
            for i in inference
        )
        assert art["latency_ms"] == summary["total_wall_ms"]
    adapter = BenchmarkTaskAdapter(dataset_root=DATASET)
    truths, docs = load_ground_truth_map(DATASET, "dev"), load_corpus_doc_map(DATASET, "dev")
    evals, batch = evaluate_batch(
        artifacts,
        truths,
        docs,
        task_doc_ids=adapter.task_doc_ids_map(),
        evaluator_version=EVALUATOR_V3_VERSION,
    )
    by_cell: dict[str, list[tuple[dict[str, Any], Any]]] = defaultdict(list)
    for trace, ev in zip(traces, evals, strict=True):
        by_cell[f"{ev.regime}:{ev.strategy}"].append((trace, ev))
    cells: dict[str, Any] = {}
    for key, rows in sorted(by_cell.items()):
        arts = [r["artifact"] for r, _ in rows]
        answers = [e for _, e in rows if e.observed_terminal == "ANSWER"]
        usage: Counter[str] = Counter()
        routes: Counter[str] = Counter()
        errors: list[float] = []
        predictions: list[dict[str, Any]] = []
        unknown_fallbacks = 0
        inference_ms = load_ms = 0.0
        for trace, ev in rows:
            summary = trace["runtime_summary"]
            routes.update(d["selected_tier"] for d in summary["routing_decisions"])
            steps = summary["steps"]
            llm_steps = [s for s in steps.values() if s.get("executor_kind") == "llm"]
            for sid, step in steps.items():
                for attempt in step.get("attempts", []):
                    inf = attempt.get("inference")
                    if inf:
                        usage[attempt["model_tag"]] += 1
                        inference_ms += float(inf.get("executor_wall_ms") or 0)
                        load_ms += float(inf.get("load_duration_ms") or 0)
                selection = next(
                    (
                        a["cost_selection"]
                        for a in step.get("attempts", [])
                        if a.get("cost_selection") and a["cost_selection"].get("estimates")
                    ),
                    None,
                )
                if not selection or selection.get("selected_tier") is None:
                    continue
                estimate = next(
                    e for e in selection["estimates"] if e["tier"] == selection["selected_tier"]
                )
                is_request = "steps" in estimate
                components = estimate["steps"] if is_request else [estimate]
                unknown_fallbacks += int(
                    selection.get("used_fallback", False)
                    and any(s["success"]["task_count"] == 0 for s in components)
                )
                predicted = estimate.get("expected_latency_ms")
                actual = (
                    sum(float(s["duration_ms"]) for s in llm_steps)
                    if is_request
                    else (float(step["duration_ms"]))
                )
                if predicted is not None:
                    errors.append(actual - predicted)
                    predictions.append(
                        {
                            "run_id": ev.run_id,
                            "step": sid,
                            "scope": "request_llm_steps" if is_request else "step",
                            "predicted_ms": predicted,
                            "actual_ms": actual,
                            "actual_minus_predicted_ms": actual - predicted,
                            "full_llm_plan_executed": sum(
                                bool(s.get("executed")) for s in llm_steps
                            )
                            == 2,
                        }
                    )
        calibration_abstains = sum(
            e.observed_terminal == "ABSTAIN"
            and "Insufficient calibrated quality evidence".lower()
            in str(t["artifact"].get("terminal_reason", "")).lower()
            for t, e in rows
        )
        cells[key] = {
            "n": len(rows),
            "pass": sum(e.task_correct for _, e in rows),
            "verdicts": dict(Counter(e.verdict.value for _, e in rows)),
            "terminal_outcomes": dict(Counter(a["terminal_outcome"] for a in arts)),
            "answer_count": len(answers),
            "answer_coverage": len(answers) / len(rows),
            "selective_risk": (
                sum(not e.task_correct for e in answers) / len(answers) if answers else None
            ),
            "calibration_abstentions": calibration_abstains,
            "out_of_prompt_support_fallback_selections": unknown_fallbacks,
            "latency_all": latency([a["latency_ms"] for a in arts]),
            "latency_correct": latency(
                [t["artifact"]["latency_ms"] for t, e in rows if e.task_correct]
            ),
            "latency_by_outcome": {
                outcome: latency(
                    [a["latency_ms"] for a in arts if a["terminal_outcome"] == outcome]
                )
                for outcome in sorted({a["terminal_outcome"] for a in arts})
            },
            "prompt_tokens": sum(a["prompt_tokens"] for a in arts),
            "generation_tokens": sum(a["eval_tokens"] for a in arts),
            "cold_loads": sum(a["cold_load_count"] for a in arts),
            "evictions": sum(a["eviction_count"] for a in arts),
            "escalations": sum(a["total_escalations"] for a in arts),
            "routing_total_ms": sum(a["routing_wall_ms"] for a in arts),
            "model_calls": dict(usage),
            "routing_step_plans": dict(routes),
            "inference_executor_total_ms": inference_ms,
            "ollama_load_total_ms": load_ms,
            "prediction_error": {
                "n": len(errors),
                "bias_actual_minus_predicted_ms": mean(errors) if errors else None,
                "mae_ms": mean(abs(e) for e in errors) if errors else None,
                "rmse_ms": math.sqrt(mean(e * e for e in errors)) if errors else None,
                "records": predictions,
                "complete_request_plan_mae_ms": (
                    mean(
                        abs(p["actual_minus_predicted_ms"])
                        for p in predictions
                        if p["scope"] == "request_llm_steps" and p["full_llm_plan_executed"]
                    )
                    if any(
                        p["scope"] == "request_llm_steps" and p["full_llm_plan_executed"]
                        for p in predictions
                    )
                    else None
                ),
            },
            "family_clusters": len({e.family_id for _, e in rows}),
            "early_termination_count": sum(a["terminal_outcome"] != "ANSWER" for a in arts),
        }
    # Independent arithmetic above must agree with the production aggregator.
    stats = build_statistical_readiness_report(evals)
    for key, value in cells.items():
        production = stats["by_regime_strategy"][key]["overall"]
        assert value["pass"] == production["pass_count"]
        assert value["prompt_tokens"] == production["overhead"]["total_prompt_tokens"]
        assert value["generation_tokens"] == production["overhead"]["total_eval_tokens"]
        # The production naive sum is rounded to 0.001 ms; mean uses a
        # compensated sum. Compare at the declared output resolution.
        assert math.isclose(
            value["latency_all"]["mean_ms"],
            production["latency"]["failure_aware_all_runs"]["mean_ms"],
            rel_tol=0.0,
            abs_tol=0.000501,
        )
    pairs: dict[str, Any] = {}
    lookup = {(e.regime, e.strategy, e.task_id): (t, e) for t, e in zip(traces, evals, strict=True)}
    for regime in criteria["regimes"]:
        for left, right in itertools.combinations(criteria["strategies"], 2):
            counts: Counter[str] = Counter()
            quality: dict[str, list[float]] = defaultdict(list)
            wall: dict[str, list[float]] = defaultdict(list)
            matched: list[dict[str, Any]] = []
            for tid in criteria["tasks"]:
                lt, le = lookup[regime, left, tid]
                rt, re = lookup[regime, right, tid]
                counts[f"{int(le.task_correct)}{int(re.task_correct)}"] += 1
                quality[le.family_id].append(float(re.task_correct) - float(le.task_correct))
                wall[le.family_id].append(
                    rt["artifact"]["latency_ms"] - lt["artifact"]["latency_ms"]
                )
                if le.task_correct and re.task_correct:
                    matched.append(
                        {
                            "task_id": tid,
                            "left_ms": lt["artifact"]["latency_ms"],
                            "right_ms": rt["artifact"]["latency_ms"],
                            "both_answer": le.observed_terminal == re.observed_terminal == "ANSWER",
                        }
                    )
            pairs[f"{regime}:{left}_vs_{right}"] = {
                "n": 12,
                "counts_left_right_correct": dict(counts),
                "task_accuracy_delta_right_minus_left": (counts["01"] - counts["10"]) / 12,
                "quality_family_bootstrap": paired_bootstrap(quality),
                "latency_family_bootstrap_right_minus_left": paired_bootstrap(wall),
                "matched_correct": {
                    "n": len(matched),
                    "tasks": matched,
                    "left": latency([m["left_ms"] for m in matched]),
                    "right": latency([m["right_ms"] for m in matched]),
                },
                "matched_correct_answer": {
                    "left": latency([m["left_ms"] for m in matched if m["both_answer"]]),
                    "right": latency([m["right_ms"] for m in matched if m["both_answer"]]),
                },
            }
    historical: dict[str, Any] = {}
    for stage, pattern in (
        ("stage6b", "stage6b_live_dev_runs_*Z.jsonl"),
        ("stage6b1", "stage6b1_live_dev_runs_*Z.jsonl"),
    ):
        path = next((ROOT / "bench/results" / stage).glob(pattern))
        arts = [
            BenchmarkRunArtifact.model_validate_json(json.dumps(r["artifact"]))
            for r in read_rows(path)
        ]
        old, _ = evaluate_batch(
            arts,
            truths,
            docs,
            task_doc_ids=adapter.task_doc_ids_map(),
            evaluator_version=EVALUATOR_V2_VERSION,
        )
        current, summary = evaluate_batch(
            arts,
            truths,
            docs,
            task_doc_ids=adapter.task_doc_ids_map(),
            evaluator_version=EVALUATOR_V3_VERSION,
        )
        historical[stage] = {
            "batch_v3": summary,
            "changes": [
                {
                    "run_id": a.run_id,
                    "old": a.verdict.value,
                    "new": b.verdict.value,
                    "old_modes": [m.value for m in a.failure_modes],
                    "new_modes": [m.value for m in b.failure_modes],
                }
                for a, b in zip(old, current, strict=True)
                if a.verdict != b.verdict or a.failure_modes != b.failure_modes
            ],
        }
    _, fixtures = run_evaluator_fixture_validation(DATASET, evaluator_version=EVALUATOR_V3_VERSION)
    worksheets = ROOT / "bench/results/stage6b1/adjudication_worksheets"
    annotations = import_human_annotations(worksheets / "annotations_template.jsonl")
    keys = [
        BlindedKeyEntry.model_validate(r)
        for r in json.loads((worksheets / "private_unblinding_key.json").read_text())
    ]
    _, human = reconcile_human_annotations(annotations=annotations, key_entries=keys)
    report = {
        "schema_version": "stage6b2_recomputed_v1",
        "batch": batch,
        "cells": cells,
        "paired_by_regime": pairs,
        "historical_v3_rescoring": historical,
        "current_fixture_summary": fixtures.model_dump(mode="json"),
        "human_review": {**human, "pending_existing_items": len(keys) - len(annotations)},
        "source_raw_sha256": hashlib.sha256((OUT / "live_dev_runs.jsonl").read_bytes()).hexdigest(),
        "held_out_inference_runs": 0,
    }
    return report, [e.model_dump(mode="json") for e in evals]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Create new outputs once")
    args = parser.parse_args()
    verify_full_operand_audit()
    report, evaluations = recompute()
    if args.write:
        with (OUT / "summary.json").open("x", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=2, sort_keys=True)
            fh.write("\n")
        with (OUT / "evaluations.jsonl").open("x", encoding="utf-8", newline="\n") as fh:
            for row in evaluations:
                fh.write(json.dumps(row, sort_keys=True) + "\n")
        arts = [
            BenchmarkRunArtifact.model_validate_json(json.dumps(r["artifact"]))
            for r in read_rows(OUT / "live_dev_runs.jsonl")
        ]
        adapter = BenchmarkTaskAdapter(dataset_root=DATASET)
        docs, gt = load_corpus_doc_map(DATASET, "dev"), load_ground_truth_map(DATASET, "dev")
        evs, _ = evaluate_batch(
            arts,
            gt,
            docs,
            task_doc_ids=adapter.task_doc_ids_map(),
            evaluator_version=EVALUATOR_V3_VERSION,
        )
        selected = {e.run_id for i, e in enumerate(evs) if e.unresolved_semantic or i % 8 == 0}
        export_blinded_bundle(
            artifacts=[a for a in arts if a.run_id in selected],
            evaluations=[e for e in evs if e.run_id in selected],
            corpus_docs=docs,
            task_doc_ids=adapter.task_doc_ids_map(),
            output_dir=OUT / "adjudication_worksheets",
        )
        # Repair the reviewer-facing presentation of all 19 historical items in a
        # new destination; retain original worksheets, keys, outputs and verdicts.
        old_dir = ROOT / "bench/results/stage6b1"
        old_keys = json.loads(
            (old_dir / "adjudication_worksheets/private_unblinding_key.json").read_text(
                encoding="utf-8"
            )
        )
        old_ids = {r["run_id"] for r in old_keys}
        old_arts = [
            BenchmarkRunArtifact.model_validate_json(json.dumps(r["artifact"]))
            for r in read_rows(next(old_dir.glob("stage6b1_live_dev_runs_*Z.jsonl")))
            if r["artifact"]["run_id"] in old_ids
        ]
        old_evals = [
            EvaluatedTaskResult.model_validate_json(json.dumps(r))
            for r in read_rows(next(old_dir.glob("stage6b1_live_dev_eval_*Z.jsonl")))
            if r["run_id"] in old_ids
        ]
        export_blinded_bundle(
            artifacts=old_arts,
            evaluations=old_evals,
            corpus_docs=docs,
            task_doc_ids=adapter.task_doc_ids_map(),
            output_dir=OUT / "recovered_stage6b1_worksheets",
        )
    else:
        assert report == json.loads((OUT / "summary.json").read_text(encoding="utf-8"))
        assert evaluations == read_rows(OUT / "evaluations.jsonl")
        for folder in ("adjudication_worksheets", "recovered_stage6b1_worksheets"):
            items = read_rows(OUT / folder / "blinded_adjudication_items.jsonl")
            assert all(r["model_response"]["terminal_reason"] is None for r in items)
            assert not import_human_annotations(OUT / folder / "annotations_template.jsonl")
        assert (
            len(read_rows(OUT / "recovered_stage6b1_worksheets/blinded_adjudication_items.jsonl"))
            == 19
        )
    print(
        json.dumps(
            {
                "status": "VERIFIED",
                "batch": report["batch"],
                "cells": len(report["cells"]),
                "held_out_inference_runs": 0,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
