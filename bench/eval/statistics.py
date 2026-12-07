"""Statistical-readiness aggregation, family clustering, and paired E/F comparisons."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from bench.eval.schema import EvaluatedTaskResult, EvaluationFailureMode, EvaluationVerdict


def _percentile(sorted_vals: list[float], pct: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 3)
    pos = (len(sorted_vals) - 1) * pct
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return round(sorted_vals[lo], 3)
    interp = sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)
    return round(interp, 3)


def _latency_summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0, "mean_ms": None, "p50_ms": None, "p95_ms": None, "max_ms": None}
    s = sorted(values)
    return {
        "n": len(s),
        "mean_ms": round(sum(s) / len(s), 3),
        "p50_ms": _percentile(s, 0.50),
        "p95_ms": _percentile(s, 0.95),
        "max_ms": round(s[-1], 3),
    }


def _family_cluster_stats(rows: list[EvaluatedTaskResult]) -> dict[str, Any]:
    """Compute equal-weight family-cluster mean and CR1 cluster-robust SE."""
    by_fam: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        by_fam[row.family_id].append(1.0 if row.task_correct else 0.0)
    cluster_means = [sum(vals) / len(vals) for vals in by_fam.values()]
    g = len(cluster_means)
    if g == 0:
        return {"family_clusters": 0, "cluster_mean": 0.0, "cluster_se": None}
    mean_c = sum(cluster_means) / g
    if g < 2:
        return {
            "family_clusters": g,
            "cluster_mean": round(mean_c, 6),
            "cluster_se": None,
        }
    var_c = sum((m - mean_c) ** 2 for m in cluster_means) / (g - 1)
    se_c = math.sqrt(var_c / g)
    return {
        "family_clusters": g,
        "cluster_mean": round(mean_c, 6),
        "cluster_se": round(se_c, 6),
    }


def _summarize_group(rows: list[EvaluatedTaskResult]) -> dict[str, Any]:
    n = len(rows)
    passed = sum(1 for r in rows if r.task_correct)
    unresolved = sum(1 for r in rows if r.verdict == EvaluationVerdict.UNRESOLVED)
    infra = sum(1 for r in rows if EvaluationFailureMode.INFRA_FAILURE in r.failure_modes)
    ans_rows = [r for r in rows if r.observed_terminal == "ANSWER"]
    ans_correct = sum(1 for r in ans_rows if r.task_correct)
    abstain_cnt = sum(1 for r in rows if r.observed_terminal == "ABSTAIN")
    refuse_cnt = sum(1 for r in rows if r.observed_terminal == "REFUSE")

    all_lat = [
        float(r.raw_metrics["latency_ms"])
        for r in rows
        if r.raw_metrics.get("latency_ms") is not None
    ]
    correct_lat = [
        float(r.raw_metrics["latency_ms"])
        for r in rows
        if r.task_correct and r.raw_metrics.get("latency_ms") is not None
    ]
    answer_lat = [
        float(r.raw_metrics["latency_ms"])
        for r in ans_rows
        if r.raw_metrics.get("latency_ms") is not None
    ]

    prompt_toks = sum(int(r.raw_metrics.get("prompt_tokens") or 0) for r in rows)
    eval_toks = sum(int(r.raw_metrics.get("eval_tokens") or 0) for r in rows)
    routing_ms = sum(float(r.raw_metrics.get("routing_wall_ms") or 0.0) for r in rows)
    attempts = sum(int(r.raw_metrics.get("total_attempts") or 0) for r in rows)
    escalations = sum(int(r.raw_metrics.get("total_escalations") or 0) for r in rows)
    cold_loads = sum(int(r.raw_metrics.get("cold_load_count") or 0) for r in rows)
    evictions = sum(int(r.raw_metrics.get("eviction_count") or 0) for r in rows)

    return {
        "total_runs": n,
        "pass_count": passed,
        "fail_count": n - passed - unresolved,
        "unresolved_count": unresolved,
        "infra_failure_count": infra,
        "strict_accuracy": round(passed / n, 6) if n else 0.0,
        "upper_bound_if_unresolved_pass": round((passed + unresolved) / n, 6) if n else 0.0,
        "family_clustered": _family_cluster_stats(rows),
        "selective_prediction": {
            "answer_count": len(ans_rows),
            "answer_coverage": round(len(ans_rows) / n, 6) if n else 0.0,
            "selective_accuracy_on_answer": (
                round(ans_correct / len(ans_rows), 6) if ans_rows else None
            ),
            "selective_risk_on_answer": (
                round(1.0 - (ans_correct / len(ans_rows)), 6) if ans_rows else None
            ),
            "abstain_count": abstain_cnt,
            "refuse_count": refuse_cnt,
        },
        "latency": {
            "failure_aware_all_runs": _latency_summary(all_lat),
            "correct_only_runs": _latency_summary(correct_lat),
            "answered_runs": _latency_summary(answer_lat),
        },
        "overhead": {
            "total_prompt_tokens": prompt_toks,
            "total_eval_tokens": eval_toks,
            "total_tokens": prompt_toks + eval_toks,
            "mean_tokens_per_run": round((prompt_toks + eval_toks) / n, 3) if n else 0.0,
            "total_routing_wall_ms": round(routing_ms, 3),
            "mean_routing_wall_ms": round(routing_ms / n, 3) if n else 0.0,
            "total_attempts": attempts,
            "total_escalations": escalations,
            "total_cold_loads": cold_loads,
            "total_evictions": evictions,
        },
    }


def _paired_comparison(
    rows_a: dict[tuple[str, str], EvaluatedTaskResult],
    rows_b: dict[tuple[str, str], EvaluatedTaskResult],
    *,
    left_label: str,
    right_label: str,
    margin: float = -0.03,
) -> dict[str, Any]:
    """Compare right minus left (`acc(right) - acc(left)`) over matched (regime, task_id) pairs."""
    matched_keys = sorted(set(rows_a) & set(rows_b))
    if not matched_keys:
        return {
            "left": left_label,
            "right": right_label,
            "matched_pairs": 0,
            "status": "NO_MATCHED_PAIRS",
        }

    both_pass = left_only = right_only = both_fail = 0
    fam_deltas: dict[str, list[float]] = defaultdict(list)
    lat_deltas: list[float] = []

    for key in matched_keys:
        la, rb = rows_a[key], rows_b[key]
        if la.task_correct and rb.task_correct:
            both_pass += 1
        elif la.task_correct and not rb.task_correct:
            left_only += 1
        elif not la.task_correct and rb.task_correct:
            right_only += 1
        else:
            both_fail += 1
        fam_deltas[la.family_id].append(
            (1.0 if rb.task_correct else 0.0) - (1.0 if la.task_correct else 0.0)
        )
        if (
            la.raw_metrics.get("latency_ms") is not None
            and rb.raw_metrics.get("latency_ms") is not None
        ):
            lat_deltas.append(
                float(rb.raw_metrics["latency_ms"]) - float(la.raw_metrics["latency_ms"])
            )

    n = len(matched_keys)
    task_delta = (right_only - left_only) / n
    cluster_means = [sum(v) / len(v) for v in fam_deltas.values()]
    g = len(cluster_means)
    c_mean = sum(cluster_means) / g
    c_se = (
        math.sqrt(sum((m - c_mean) ** 2 for m in cluster_means) / (g * (g - 1))) if g >= 2 else None
    )
    # Normal-approx one-sided 95% lower bound (z=1.64485) when sufficiently powered (>=10 clusters)
    ci90_low = round(c_mean - 1.64485 * c_se, 6) if c_se is not None else None
    ci90_high = round(c_mean + 1.64485 * c_se, 6) if c_se is not None else None

    if g < 10 or c_se is None:
        ni_status = "UNDERPOWERED_DEV_SAMPLE"
    elif ci90_low is not None and ci90_low >= margin:
        ni_status = "NON_INFERIOR"
    elif ci90_high is not None and ci90_high < margin:
        ni_status = "INFERIOR"
    else:
        ni_status = "INCONCLUSIVE"

    return {
        "left": left_label,
        "right": right_label,
        "matched_pairs": n,
        "family_clusters": g,
        "both_pass": both_pass,
        "left_only_pass": left_only,
        "right_only_pass": right_only,
        "both_fail": both_fail,
        "task_level_accuracy_delta": round(task_delta, 6),
        "cluster_mean_accuracy_delta": round(c_mean, 6),
        "cluster_delta_se": round(c_se, 6) if c_se is not None else None,
        "one_sided_95_ni_lower_bound": ci90_low,
        "two_sided_90_ci": [ci90_low, ci90_high] if ci90_low is not None else None,
        "non_inferiority_margin": margin,
        "non_inferiority_status": ni_status,
        "mean_latency_delta_ms": (
            round(sum(lat_deltas) / len(lat_deltas), 3) if lat_deltas else None
        ),
    }


def build_statistical_readiness_report(results: list[EvaluatedTaskResult]) -> dict[str, Any]:
    """Generate stratified, family-clustered, non-pooled statistical readiness tables."""
    by_regime_strategy: dict[str, list[EvaluatedTaskResult]] = defaultdict(list)
    by_strategy_pairs: dict[str, dict[tuple[str, str], EvaluatedTaskResult]] = defaultdict(dict)

    for res in results:
        regime = res.regime or "unknown"
        strat = res.strategy or "unknown"
        by_regime_strategy[f"{regime}:{strat}"].append(res)
        by_strategy_pairs[strat][(regime, res.task_id)] = res

    strategy_tables: dict[str, Any] = {}
    for key in sorted(by_regime_strategy):
        group = by_regime_strategy[key]
        strat_entry: dict[str, Any] = {
            "overall": _summarize_group(group),
            "by_workflow": {},
            "by_major_category": {},
            "by_subtype": {},
            "by_difficulty": {},
        }
        extractors: tuple[tuple[str, Callable[[EvaluatedTaskResult], str]], ...] = (
            ("by_workflow", lambda r: r.workflow),
            ("by_major_category", lambda r: r.major_category),
            ("by_subtype", lambda r: r.subtype),
            ("by_difficulty", lambda r: r.difficulty_level),
        )
        for axis_name, extractor in extractors:
            buckets: dict[str, list[EvaluatedTaskResult]] = defaultdict(list)
            for item in group:
                buckets[extractor(item)].append(item)
            strat_entry[axis_name] = {
                bkey: _summarize_group(buckets[bkey]) for bkey in sorted(buckets)
            }
        strategy_tables[key] = strat_entry

    paired_comparisons: dict[str, Any] = {}
    for left, right in (("E", "F"), ("E_noesc", "F"), ("B", "F"), ("E_noesc", "E"), ("B", "E")):
        if left in by_strategy_pairs and right in by_strategy_pairs:
            paired_comparisons[f"{left}_vs_{right}"] = _paired_comparison(
                by_strategy_pairs[left],
                by_strategy_pairs[right],
                left_label=left,
                right_label=right,
            )

    return {
        "schema_version": "stage6b_stat_readiness_v1",
        "total_evaluated_runs": len(results),
        "held_out_inference_runs": 0,
        "pooling_policy": "never_pool_distinct_variants_or_correlated_family_variants",
        "non_inferiority_margin_d8": -0.03,
        "by_regime_strategy": strategy_tables,
        "paired_comparisons": paired_comparisons,
    }
