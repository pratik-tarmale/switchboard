"""Fixed analytical prediction and switching diagnostics; no fitted held-out coefficients."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean
from typing import Any

from switchboard.router import stage0_p1_timings


def routing(records: list[dict[str, Any]]) -> dict[str, Any]:
    errors: dict[str, list[float]] = defaultdict(list)
    selections: dict[tuple[str, int, str, str], list[dict[str, Any]]] = defaultdict(list)
    by_cell = {}
    for record in records:
        cell = record["cell"]
        key = cell["regime"], cell["repeat"], cell["task_id"], cell["variant"]
        by_cell[key] = record
        steps = record.get("runtime_summary", {}).get("steps", {})
        for step in steps.values():
            for attempt in step.get("attempts", []):
                selection = attempt.get("cost_selection")
                if (
                    not selection
                    or not selection.get("selected_tier")
                    or not selection.get("estimates")
                ):
                    continue
                estimate = next(
                    e for e in selection["estimates"] if e["tier"] == selection["selected_tier"]
                )
                selections[key].append(estimate)
                request = "steps" in estimate
                actual = (
                    sum(
                        float(s.get("duration_ms", 0))
                        for s in steps.values()
                        if s.get("executor_kind") == "llm"
                    )
                    if request
                    else step["duration_ms"]
                )
                predicted = estimate.get("expected_latency_ms")
                if predicted is not None:
                    errors[
                        f"{cell['regime']}:{cell['variant']}:" + ("request" if request else "step")
                    ].append(actual - predicted)
                # One pre-step path prediction already includes expected escalation.
                # Do not add the later escalation decision as another initial step.
                break
    timings = stage0_p1_timings()
    warm = {t.tier.value: t.warm_load_ms for t in timings}
    # Stage 0 measured model timing terms plus the frozen, ASSUMED guard increment.
    swap_cost = mean(t.switch_load_ms - t.warm_load_ms + t.unload_ms + 100.0 for t in timings)
    predictions = []
    buckets: dict[str, list[float]] = defaultdict(list)
    for key, selected in selections.items():
        regime, repeat, task, variant = key
        if variant != "E" or len(selected) != 2:
            continue
        fkey = regime, repeat, task, "F"
        fselected = selections.get(fkey, [])
        if len(fselected) != 1 or "steps" not in fselected[0]:
            continue
        # Identify E step ordering via executed steps rather than alphabetic JSON key order.
        original = by_cell[key]["runtime_summary"]
        ordered = []
        for sid in original["execution_order"]:
            for a in original["steps"][sid].get("attempts", []):
                s = a.get("cost_selection")
                if s and s.get("selected_tier") and s.get("estimates"):
                    ordered.append(
                        next(e for e in s["estimates"] if e["tier"] == s["selected_tier"])
                    )
                    break
        if len(ordered) != 2:
            continue
        baseline = sum(float(e["expected_latency_ms"]) for e in ordered)
        removable = 0.0
        for index, e in enumerate(ordered):
            initial = e["initial"]
            if index:
                removable += (
                    max(0.0, initial["loading_ms"] - warm[e["tier"]]) + initial["switching_ms"]
                )
            if e.get("escalation"):
                escalation = e["escalation"]
                probability = e["eligible_failure"]["mean"]
                # Explicit worst-case fallback cost charge; not an invented rate.
                weight = 1.0 if probability is None else probability
                removable += weight * (
                    max(0.0, escalation["loading_ms"] - warm["large"]) + escalation["switching_ms"]
                )
        e0 = baseline - removable
        threshold = (fselected[0]["expected_latency_ms"] - e0) / (2 * swap_cost)
        erow, frow = by_cell[key], by_cell[fkey]
        rate = erow["artifact"]["eviction_count"] / 2
        bucket = (
            "0"
            if rate == 0
            else "(0,.25)"
            if rate < 0.25
            else "[.25,.5)"
            if rate < 0.5
            else ("[.5,.75)" if rate < 0.75 else "[.75,1)" if rate < 1 else ">=1")
        )
        delta = erow["artifact"]["latency_ms"] - frow["artifact"]["latency_ms"]
        buckets[regime + ":" + bucket].append(delta)
        predictions.append(
            {
                "regime": regime,
                "repeat": repeat,
                "task_id": task,
                "predicted_swap_rate_break_even": threshold,
                "observed_swaps_per_mandatory_llm_step": rate,
                "expected_E_no_incremental_swaps_ms": e0,
                "expected_F_ms": fselected[0]["expected_latency_ms"],
                "observed_E_minus_F_ms": delta,
                "scope": "causal per-step estimates, not an upfront oracle",
                "threshold_in_observed_domain": 0 <= threshold <= 1.5,
            }
        )
    return {
        "prediction_error_actual_minus_predicted_ms": {
            k: {"n": len(v), "bias": mean(v), "mae": mean(abs(x) for x in v)}
            for k, v in sorted(errors.items())
        },
        "break_even": {
            "eligible_E_records": sum(k[3] == "E" for k in by_cell),
            "threshold_count": len(predictions),
            "formula": "(T_F-T_E0)/(2*C_swap)",
            "fixed_swap_increment_ms": swap_cost,
            "includes_assumed_guard_increment_ms": 100.0,
            "predictions": predictions,
            "natural_swap_buckets": {
                k: {"n": len(v), "mean_E_minus_F_ms": mean(v)} for k, v in sorted(buckets.items())
            },
            "quality_comparability_required": True,
            "fit_to_held_out": False,
        },
    }
