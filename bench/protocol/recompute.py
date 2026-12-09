"""Post-hoc recomputation from durable records, without importing labels online."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Literal

from bench.eval.evaluator import load_corpus_doc_map, load_ground_truth_map
from bench.eval.schema import BenchmarkRunArtifact
from bench.protocol.adjudication import export
from bench.protocol.analysis import paired, retention_contrasts, summary
from bench.protocol.diagnostics import routing
from bench.protocol.evaluation import evaluate
from bench.protocol.journal import Journal, read_event_prefix
from bench.protocol.manifest import DATASET, FROZEN, base_plan, config, identity, rows


def recompute(
    output: Path,
    *,
    held_out: bool,
    finalize_missing: bool = False,
    review_output: Path | None = None,
    development_plan: list[dict[str, Any]] | None = None,
    base_only: bool = False,
    controls_only: bool = False,
) -> dict[str, Any]:
    if base_only and controls_only:
        raise ValueError("Base and control analyses must use separate namespaces")
    cfg = config()
    namespace = {"config": cfg, "live": held_out}
    if controls_only:
        namespace["controls_after_review"] = True
    journal = Journal(output, identity(namespace))
    completed = journal.verify()
    modes = {r["is_simulated"] for r in completed if isinstance(r.get("is_simulated"), bool)}
    if len(modes) > 1:
        raise ValueError("Simulated and genuine inference cannot share one analysis namespace")
    simulated = next(iter(modes)) if modes else None
    split: Literal["dev", "held_out"] = "held_out" if held_out else "dev"
    if held_out:
        if development_plan is not None:
            raise ValueError("Cannot substitute a development plan for the held-out matrix")
        plan = rows(FROZEN / "runs.jsonl")
    else:
        plan = (
            development_plan
            if development_plan is not None
            else sorted([r["cell"] for r in completed], key=lambda r: r["sequence"])
        )
        if any(c["split"] != "dev" for c in plan):
            raise ValueError("Development analysis cannot include held-out cells")
        # A mock run's limited plan is diagnostic, not a 72-task benchmark.
    if base_only:
        plan = base_plan(plan)
    elif controls_only:
        plan = [c for c in plan if c.get("phase") == "controls"]
    by_id = {r["cell"]["run_id"]: r for r in completed}
    if len({c["run_id"] for c in plan}) != len(plan):
        raise ValueError("Analysis plan contains duplicate identities")
    assert len(by_id) == len(completed)
    assert set(by_id) <= {r["run_id"] for r in plan}, "Unexpected or duplicate run identity"
    pending = len(plan) - len(completed)
    if pending and not finalize_missing:
        return {
            "status": "INCOMPLETE",
            "planned": len(plan),
            "completed": len(completed),
            "pending": pending,
            "primary_inference_permitted": False,
            "is_simulated": simulated,
        }
    truths = load_ground_truth_map(DATASET, split, allow_held_out=held_out)
    docs = load_corpus_doc_map(DATASET, split, allow_held_out=held_out)
    tasks = {r["task_id"]: r for r in rows(DATASET / split / "tasks.jsonl")}
    artifacts, evaluations, observations = [], [], []
    for cell in plan:
        record = by_id.get(cell["run_id"])
        if record and record["cell"] != cell:
            raise ValueError("Raw record does not match the frozen plan")
        missing = not record or record["artifact"] is None
        art = (
            None
            if missing
            else BenchmarkRunArtifact.model_validate_json(json.dumps((record or {})["artifact"]))
        )
        truth = truths[cell["task_id"]]
        ev = (
            evaluate(art, truth, docs, tasks[cell["task_id"]]["document_ids"], held_out=held_out)
            if art
            else None
        )
        if art and ev:
            assert (
                art.run_id == cell["run_id"]
                and art.task_id == cell["task_id"]
                and art.split == split
            )
            assert not held_out or not (record or {})["is_simulated"], (
                "Simulation cannot enter held-out results"
            )
            artifacts.append(art)
            evaluations.append(ev)
        raw = record.get("runtime_summary", {}) if record else {}
        attempts = [
            a
            for s in raw.get("steps", {}).values()
            for a in s.get("attempts", [])
            if a.get("inference")
        ]
        events, torn = read_event_prefix(journal.event_path(cell["run_id"]))
        starts = [e for e in events if e["event"] == "inference_started"]
        finishes = [e for e in events if e["event"] == "inference_finished"]
        if missing:
            # Preserve observed work even when the final workflow record was lost.
            attempts = [
                {
                    "model_tag": e["result"]["model_tag"],
                    "inference": {
                        **e["result"]["telemetry"],
                        "executor_wall_ms": (e["result"].get("overhead") or {}).get(
                            "executor_total_wall_ns", 0
                        )
                        / 1_000_000,
                        "residency_before": e["result"]["residency_before"]["status"],
                        "status": e["result"]["status"],
                        "evicted_model_tags": (e["result"].get("overhead") or {}).get(
                            "evicted_model_tags", []
                        ),
                    },
                }
                for e in finishes
            ]
        prompt = sum(a["inference"].get("prompt_eval_count") or 0 for a in attempts)
        generation = sum(a["inference"].get("eval_count") or 0 for a in attempts)
        if art:
            assert art.prompt_tokens == prompt and art.eval_tokens == generation
        observations.append(
            {
                **cell,
                "family_id": truth.family_id,
                "category": truth.major_category,
                "difficulty": truth.difficulty.level,
                "correct": bool(ev and ev.task_correct),
                "unresolved": bool(ev and ev.unresolved_semantic),
                "missing": missing,
                "telemetry_incomplete": torn
                or len(starts) != len(finishes)
                or any(
                    a["inference"].get("prompt_eval_count") is None
                    or a["inference"].get("eval_count") is None
                    for a in attempts
                ),
                "uncompleted_model_calls": len(starts) - len(finishes),
                "outcome": art.terminal_outcome if art else "INFRA_MISSING",
                "analysis_latency_ms": cfg["execution"]["max_total_latency_ms"]
                if art is None
                else art.latency_ms,
                "latency_imputed": missing,
                "prompt_tokens": prompt,
                "generation_tokens": generation,
                "calls": dict(Counter(a["model_tag"] for a in attempts)),
                "evictions": sum(
                    len(a["inference"].get("evicted_model_tags", [])) for a in attempts
                ),
                "cold_loads": sum(
                    a["inference"]["residency_before"] == "not_resident"
                    and a["inference"]["status"] == "succeeded"
                    for a in attempts
                ),
                "routing_ms": float(raw.get("total_routing_wall_ms", 0)),
                "escalations": int(raw.get("total_escalations", 0)),
                "resource_guard_ms": float(raw.get("total_resource_guard_ms", 0)),
                "eviction_ms": float(raw.get("total_eviction_ms", 0)),
                "inference_ms": sum(a["inference"].get("executor_wall_ms") or 0 for a in attempts),
                "calibration_abstention": bool(
                    art
                    and art.terminal_outcome == "ABSTAIN"
                    and "insufficient calibrated quality evidence"
                    in str(art.terminal_reason).lower()
                ),
            }
        )
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in observations:
        prefix = row.get("panel_id", "base")
        prefix = "" if prefix == "base" else prefix + ":"
        groups[f"{prefix}{row['regime']}:{row['variant']}"].append(row)
    pairs = {}
    comparisons = [
        ("E", "F"),
        ("E_noesc", "F"),
        ("E", "E_minus_residency"),
        ("E", "E_minus_budget"),
        ("E_keepalive0", "F_keepalive0"),
        *(("E", v) for v in ("A", "B", "C", "D")),
    ]
    allocation = json.loads((FROZEN / "schedule_allocation.json").read_text())
    panel_comparisons = {p["panel_id"]: p["comparisons"] for p in allocation["panels"]}
    for panel in sorted({r.get("panel_id", "base") for r in observations}):
        for regime in cfg["regimes"]:
            selected = [
                r
                for r in observations
                if r["regime"] == regime and r.get("panel_id", "base") == panel
            ]
            prefix = "" if panel == "base" else panel + ":"
            for left, right in comparisons if panel == "base" else panel_comparisons[panel]:
                key = f"{prefix}{regime}:{left}_minus_{right}"
                pairs[key] = paired(
                    selected,
                    left,
                    right,
                    seed=cfg["bootstrap_seed"],
                    resamples=cfg["bootstrap_resamples"],
                )
                result = pairs[key]
                if result.get("status") != "NO_PAIRS":
                    primary_scope = (
                        panel == "base" and regime == "P1-A" and (left, right) == ("E", "F")
                    )
                    result["confirmatory_primary_scope"] = primary_scope
                    result["descriptive_endpoint_condition"] = result["primary_endpoint_supported"]
                    if not primary_scope:
                        result["primary_endpoint_supported"] = False
                    result["H1_full_supported"] = bool(
                        result["primary_endpoint_supported"]
                        and result["inference_delta_95_ci_ms"][1] < 0
                        and result["p95_delta_95_ci_ms"][1] < 0
                        and not any(
                            r["telemetry_incomplete"]
                            for r in selected
                            if r["variant"] in (left, right)
                        )
                    )
    stratified = {}
    for axis in ("category", "difficulty"):
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in observations:
            p = row.get("panel_id", "base")
            prefix = "" if p == "base" else p + ":"
            buckets[f"{prefix}{row['regime']}:{row['variant']}:{row[axis]}"].append(row)
        stratified[axis] = {k: summary(v) for k, v in sorted(buckets.items())}
    if review_output is not None:
        for panel in sorted({r.get("panel_id", "base") for r in observations}):
            ids = {r["run_id"] for r in observations if r.get("panel_id", "base") == panel}
            export(
                [a for a in artifacts if a.run_id in ids],
                [e for e in evaluations if e.run_id in ids],
                docs,
                {k: v["document_ids"] for k, v in tasks.items()},
                review_output
                if panel == "base" and not any("panel_id" in c for c in plan)
                else review_output / ("panel_" + identity(panel)[:12]),
            )
    return {
        "retention_within_panel_contrasts": retention_contrasts(observations),
        "routing_diagnostics": routing(
            [r for r in completed if r["cell"].get("panel_id", "base") == "base"]
        ),
        "routing_diagnostics_by_panel": {
            p: routing([r for r in completed if r["cell"].get("panel_id", "base") == p])
            for p in sorted({r["cell"].get("panel_id", "base") for r in completed})
        },
        "paired_task_bootstrap_diagnostic": {
            regime: paired(
                [
                    {**r, "family_id": r["task_id"]}
                    for r in observations
                    if r["regime"] == regime and r.get("panel_id", "base") == "base"
                ],
                "E",
                "F",
                seed=cfg["bootstrap_seed"],
                resamples=cfg["bootstrap_resamples"],
            )
            for regime in cfg["regimes"]
        },
        "schema_version": "bench_v1_analysis_v1",
        "is_simulated": simulated,
        "status": "COMPLETE" if not pending else "FINALIZED_WITH_MISSING",
        "planned": len(plan),
        "completed": len(completed),
        "pending_imputed": pending,
        "cells": {k: summary(v) for k, v in sorted(groups.items())},
        "pairs": pairs,
        "stratified": stratified,
        "observations": observations,
        "evaluations": [e.model_dump(mode="json") for e in evaluations],
        "human_annotations": 0,
        "human_agreement": None,
        "primary_regime": "P1-A",
        "hardware_profiles": 1,
        "missing_latency_values_are_registered_cost_imputations_not_measurements": True,
    }
