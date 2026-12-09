"""Independent task/family-paired analysis; observations never become routing inputs."""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from statistics import mean
from typing import Any


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    values = sorted(values)
    pos = q * (len(values) - 1)
    low, high = math.floor(pos), math.ceil(pos)
    return values[low] + (values[high] - values[low]) * (pos - low)


def retention_contrasts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Registered mechanistic retention contrast, using all four contemporaneous arms."""
    blocks: dict[tuple[str, str, int], dict[str, dict[str, Any]]] = defaultdict(dict)
    for row in rows:
        if row.get("panel_id") == "retention":
            blocks[row["task_id"], row["regime"], row["repeat"]][row["variant"]] = row
    result = []
    for (task, regime, repeat), arms in sorted(blocks.items()):
        if set(arms) != {"E", "F", "E_keepalive0", "F_keepalive0"}:
            raise ValueError("Retention contrast needs four matched within-panel arms")
        d5 = arms["E"]["analysis_latency_ms"] - arms["F"]["analysis_latency_ms"]
        d0 = (
            arms["E_keepalive0"]["analysis_latency_ms"]
            - arms["F_keepalive0"]["analysis_latency_ms"]
        )
        result.append(
            dict(
                task_id=task,
                regime=regime,
                repeat=repeat,
                E_minus_F_5m_ms=d5,
                E_minus_F_zero_ms=d0,
                zero_minus_5m_EF_difference_ms=d0 - d5,
                all_four_correct=all(r["correct"] for r in arms.values()),
                any_latency_imputed=any(r["latency_imputed"] for r in arms.values()),
            )
        )
    return result


def paired(
    rows: list[dict[str, Any]], left: str, right: str, *, seed: int, resamples: int
) -> dict[str, Any]:
    if len({r.get("panel_id", "base") for r in rows}) > 1:
        raise ValueError("Paired comparison cannot pool different execution panels")
    lookup: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        lookup[row["task_id"], row["variant"]].append(row)
    tasks = sorted({t for t, v in lookup if v == left} & {t for t, v in lookup if v == right})
    families: dict[str, list[dict[str, Any]]] = defaultdict(list)
    task_pairs = []
    correct_latency = []
    for task in tasks:
        a, b = lookup[task, left], lookup[task, right]
        assert {r["repeat"] for r in a} == {r["repeat"] for r in b}
        item = {
            "task_id": task,
            "family": a[0]["family_id"],
            "quality": mean(r["correct"] for r in a) - mean(r["correct"] for r in b),
            "inference": mean(r["inference_ms"] for r in a) - mean(r["inference_ms"] for r in b),
            "latency": mean(r["analysis_latency_ms"] for r in a)
            - mean(r["analysis_latency_ms"] for r in b),
            "a": a,
            "b": b,
        }
        task_pairs.append(item)
        families[item["family"]].append(item)
        by_repeat = {r["repeat"]: r for r in b}
        for lrow in a:
            rrow = by_repeat[lrow["repeat"]]
            if lrow["correct"] and rrow["correct"]:
                correct_latency.append(
                    {
                        "task_id": task,
                        "repeat": lrow["repeat"],
                        "left_ms": lrow["analysis_latency_ms"],
                        "right_ms": rrow["analysis_latency_ms"],
                        "both_answer": lrow["outcome"] == rrow["outcome"] == "ANSWER",
                    }
                )
    if not tasks:
        return {"status": "NO_PAIRS"}
    groups = [families[k] for k in sorted(families)]
    rng = random.Random(seed)
    draws: dict[str, list[float]] = defaultdict(list)
    for _ in range(resamples):
        sample = [p for group in rng.choices(groups, k=len(groups)) for p in group]
        draws["quality"].append(mean(p["quality"] for p in sample))
        draws["inference"].append(mean(p["inference"] for p in sample))
        draws["latency"].append(mean(p["latency"] for p in sample))
        lvals = [r["analysis_latency_ms"] for p in sample for r in p["a"]]
        rvals = [r["analysis_latency_ms"] for p in sample for r in p["b"]]
        l95, r95 = percentile(lvals, 0.95), percentile(rvals, 0.95)
        assert l95 is not None and r95 is not None
        draws["p95_difference"].append(l95 - r95)
    point = mean(p["quality"] for p in task_pairs)
    lower = percentile(draws["quality"], 0.05)
    group_means = [mean(p["quality"] for p in group) for group in groups]
    degenerate = len(set(group_means)) == 1
    assert lower is not None
    if degenerate:
        # Bootstrap cannot reveal an unobserved discordance type. Independent
        # families, bounded differences [-1,1]: one-sided Hoeffding safeguard.
        lower = min(float(lower), point - math.sqrt(2 * math.log(20) / len(groups)))
    ni = lower is not None and lower > -0.03
    missing = any(r["latency_imputed"] for p in task_pairs for r in (*p["a"], *p["b"]))
    latency_upper = percentile(draws["latency"], 0.975)
    return {
        "left": left,
        "right": right,
        "direction": "left_minus_right",
        "task_pairs": len(tasks),
        "family_clusters": len(groups),
        "quality_delta": point,
        "inference_delta_ms": mean(p["inference"] for p in task_pairs),
        "inference_delta_95_ci_ms": [
            percentile(draws["inference"], 0.025),
            percentile(draws["inference"], 0.975),
        ],
        "quality_one_sided_95_lower": lower,
        "quality_95_ci": [percentile(draws["quality"], 0.025), percentile(draws["quality"], 0.975)],
        "degenerate_bootstrap_safeguard": degenerate,
        "non_inferiority": "NON_INFERIOR" if ni else "NOT_ESTABLISHED",
        "latency_delta_ms": mean(p["latency"] for p in task_pairs),
        "latency_delta_95_ci_ms": [percentile(draws["latency"], 0.025), latency_upper],
        "p95_delta_95_ci_ms": [
            percentile(draws["p95_difference"], 0.025),
            percentile(draws["p95_difference"], 0.975),
        ],
        "primary_endpoint_supported": ni
        and not missing
        and latency_upper is not None
        and latency_upper < 0,
        "missing_latency_blocks_primary_claim": missing,
        "matched_correct_pairs": correct_latency,
        "unresolved_asymmetric_quality_bounds": [
            mean(float(r["correct"]) for p in task_pairs for r in p["a"])
            - mean(
                float(r["correct"] or r["unresolved"] or r["missing"])
                for p in task_pairs
                for r in p["b"]
            ),
            mean(
                float(r["correct"] or r["unresolved"] or r["missing"])
                for p in task_pairs
                for r in p["a"]
            )
            - mean(float(r["correct"]) for p in task_pairs for r in p["b"]),
        ],
        "resamples": resamples,
        "seed": seed,
    }


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    answers = [r for r in rows if r["outcome"] == "ANSWER"]
    latencies = [r["analysis_latency_ms"] for r in rows]
    return {
        "n": len(rows),
        "task_count": len({r["task_id"] for r in rows}),
        "family_count": len({r["family_id"] for r in rows}),
        "strict_accuracy": mean(r["correct"] for r in rows),
        "unresolved_upper_accuracy": mean(r["correct"] or r["unresolved"] for r in rows),
        "missing": sum(r["missing"] for r in rows),
        "unresolved": sum(r["unresolved"] for r in rows),
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "answer_coverage": len(answers) / len(rows),
        "selective_risk": mean(not r["correct"] for r in answers) if answers else None,
        "latency_ms": {
            "mean": mean(latencies),
            "p50": percentile(latencies, 0.5),
            "p95": percentile(latencies, 0.95),
            "imputed_n": sum(r["latency_imputed"] for r in rows),
        },
        "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
        "generation_tokens": sum(r["generation_tokens"] for r in rows),
        "telemetry_incomplete_n": sum(r["telemetry_incomplete"] for r in rows),
        "uncompleted_model_calls": sum(r["uncompleted_model_calls"] for r in rows),
        "escalations": sum(r["escalations"] for r in rows),
        "resource_guard_ms": sum(r["resource_guard_ms"] for r in rows),
        "eviction_ms": sum(r["eviction_ms"] for r in rows),
        "calls": dict(sum((Counter(r["calls"]) for r in rows), Counter())),
        "evictions": sum(r["evictions"] for r in rows),
        "cold_loads": sum(r["cold_loads"] for r in rows),
        "routing_ms": sum(r["routing_ms"] for r in rows),
        "inference_executor_ms": sum(r["inference_ms"] for r in rows),
        "calibration_abstentions": sum(r["calibration_abstention"] for r in rows),
    }
