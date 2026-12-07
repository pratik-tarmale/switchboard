"""Shared workflow run telemetry summarization helper for W1 and W2 runners."""

from __future__ import annotations

from typing import Any

from switchboard.planner import WorkflowExecutionState


def collect_step_telemetry(
    state: WorkflowExecutionState,
) -> tuple[dict[str, dict[str, Any]], int, int, list[dict[str, str]]]:
    """Extract per-step and per-attempt telemetry, tokens, and validation failures."""
    steps_summary: dict[str, dict[str, Any]] = {}
    total_prompt_tokens = 0
    total_eval_tokens = 0
    validation_failures: list[dict[str, str]] = []

    for step_id, rec in state.step_states.items():
        if not rec.attempts:
            steps_summary[step_id] = {"state": rec.state.value, "executed": False}
            continue

        attempt_entries: list[dict[str, Any]] = []
        total_step_duration_ns = 0
        for attempt in rec.attempts:
            total_step_duration_ns += attempt.duration_ns
            inf = attempt.inference_result
            att_entry: dict[str, Any] = {
                "attempt_number": attempt.attempt_number,
                "final_state": attempt.final_state.value,
                "executor_kind": attempt.executor_kind,
                "model_tag": attempt.model_tag,
                "routing": (
                    attempt.routing_decision.model_dump(mode="json")
                    if attempt.routing_decision is not None
                    else None
                ),
                "cost_selection": attempt.cost_summary,
                "duration_ms": round(attempt.duration_ns / 1_000_000, 3),
                "validator_passed": attempt.validator_passed,
                "validator_message": attempt.validator_message,
                "error": attempt.error.model_dump(mode="json")
                if attempt.error is not None
                else None,
            }
            if inf is not None:
                tel = inf.telemetry
                if tel.prompt_eval_count is not None:
                    total_prompt_tokens += tel.prompt_eval_count
                if tel.eval_count is not None:
                    total_eval_tokens += tel.eval_count
                oh = inf.overhead
                att_entry["inference"] = {
                    "status": inf.status.value,
                    "raw_output": inf.output_text,
                    "executor_wall_ms": (
                        round(oh.executor_total_wall_ns / 1_000_000, 3) if oh is not None else None
                    ),
                    "resource_guard_ms": (
                        round(oh.resource_guard_ns / 1_000_000, 3)
                        if oh is not None and oh.resource_guard_ns is not None
                        else None
                    ),
                    "eviction_ms": (
                        round(((oh.eviction_ns or 0) + (oh.eviction_verify_ns or 0)) / 1_000_000, 3)
                        if oh is not None and oh.eviction_ns is not None
                        else None
                    ),
                    "client_wall_ms": tel.client_wall_ms,
                    "load_duration_ms": tel.load_duration_ms,
                    "prompt_eval_count": tel.prompt_eval_count,
                    "eval_count": tel.eval_count,
                    "residency_before": inf.residency_before.status.value,
                    "residency_after": inf.residency_after.status.value,
                    "resident_models_after": [m.name for m in inf.residency_after.resident_models],
                    "evicted_model_tags": list(oh.evicted_model_tags) if oh is not None else [],
                }
            if attempt.validator_passed is False and attempt.validator_message:
                validation_failures.append(
                    {"step_id": step_id, "message": attempt.validator_message}
                )
            attempt_entries.append(att_entry)

        last_entry = attempt_entries[-1]
        entry: dict[str, Any] = {
            "state": rec.state.value,
            "executed": True,
            "attempt_count": len(attempt_entries),
            "escalated": len(attempt_entries) > 1,
            "executor_kind": last_entry["executor_kind"],
            "model_tag": last_entry["model_tag"],
            "routing": last_entry["routing"],
            "cost_selection": last_entry["cost_selection"],
            "duration_ms": round(total_step_duration_ns / 1_000_000, 3),
            "validator_passed": last_entry["validator_passed"],
            "validator_message": last_entry["validator_message"],
            "error": last_entry["error"],
            "attempts": attempt_entries,
        }
        if "inference" in last_entry:
            entry["inference"] = last_entry["inference"]
        steps_summary[step_id] = entry

    return steps_summary, total_prompt_tokens, total_eval_tokens, validation_failures
