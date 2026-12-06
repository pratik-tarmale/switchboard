"""Shared workflow run telemetry summarization helper for W1 and W2 runners."""

from __future__ import annotations

from typing import Any

from switchboard.planner import WorkflowExecutionState


def collect_step_telemetry(
    state: WorkflowExecutionState,
) -> tuple[dict[str, dict[str, Any]], int, int, list[dict[str, str]]]:
    """Extract per-step telemetry, token totals, and validation failures without omission."""
    steps_summary: dict[str, dict[str, Any]] = {}
    total_prompt_tokens = 0
    total_eval_tokens = 0
    validation_failures: list[dict[str, str]] = []

    for step_id, rec in state.step_states.items():
        if not rec.attempts:
            steps_summary[step_id] = {"state": rec.state.value, "executed": False}
            continue
        attempt = rec.attempts[-1]
        inf = attempt.inference_result
        entry: dict[str, Any] = {
            "state": rec.state.value,
            "executed": True,
            "executor_kind": attempt.executor_kind,
            "model_tag": attempt.model_tag,
            "routing": (
                attempt.routing_decision.model_dump(mode="json")
                if attempt.routing_decision is not None
                else None
            ),
            "duration_ms": round(attempt.duration_ns / 1_000_000, 3),
            "validator_passed": attempt.validator_passed,
            "validator_message": attempt.validator_message,
            "error": attempt.error.model_dump(mode="json") if attempt.error is not None else None,
        }
        if inf is not None:
            tel = inf.telemetry
            if tel.prompt_eval_count is not None:
                total_prompt_tokens += tel.prompt_eval_count
            if tel.eval_count is not None:
                total_eval_tokens += tel.eval_count
            entry["inference"] = {
                "status": inf.status.value,
                "raw_output": inf.output_text,
                "executor_wall_ms": (
                    round(inf.overhead.executor_total_wall_ns / 1_000_000, 3)
                    if inf.overhead is not None
                    else None
                ),
                "client_wall_ms": tel.client_wall_ms,
                "load_duration_ms": tel.load_duration_ms,
                "prompt_eval_count": tel.prompt_eval_count,
                "eval_count": tel.eval_count,
                "residency_before": inf.residency_before.status.value,
                "residency_after": inf.residency_after.status.value,
                "evicted_model_tags": (
                    list(inf.overhead.evicted_model_tags) if inf.overhead is not None else []
                ),
            }
        if attempt.validator_passed is False and attempt.validator_message:
            validation_failures.append({"step_id": step_id, "message": attempt.validator_message})
        steps_summary[step_id] = entry

    return steps_summary, total_prompt_tokens, total_eval_tokens, validation_failures
