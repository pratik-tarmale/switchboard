"""Frozen v4: preserve v3, additionally bind every calculator operand by named slot."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from bench.dataset.schema import GroundTruth
from bench.eval.evaluator import evaluate_single_run
from bench.eval.schema import (
    EVALUATOR_V3_VERSION,
    BenchmarkRunArtifact,
    DimensionCheck,
    EvaluatedTaskResult,
    EvaluationFailureMode,
    EvaluationVerdict,
)

from switchboard.executors.retrieval import CorpusDocument

VERSION = "stage6c_eval_v4"
OPERAND_SLOTS = {
    "base": ("base_fee_usd", "base"),
    "unit": ("per_lab_fee_usd", "per_unit_fee_usd", "per_session_fee_usd", "unit_fee_usd", "unit"),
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


def evaluate(
    artifact: BenchmarkRunArtifact,
    truth: GroundTruth,
    docs: dict[str, CorpusDocument],
    allowed: list[str],
    *,
    held_out: bool = False,
) -> EvaluatedTaskResult:
    result = evaluate_single_run(
        artifact,
        truth,
        docs,
        allowed_doc_ids=allowed,
        allow_held_out=held_out,
        evaluator_version=EVALUATOR_V3_VERSION,
    )
    result = result.model_copy(update={"evaluator_version": VERSION})
    errors = []
    if artifact.terminal_outcome == "ANSWER" and truth.calculation is not None:
        for operand in truth.calculation.operands:
            aliases = OPERAND_SLOTS.get(operand.name, (operand.name,))
            raw = [
                artifact.extracted_parameters[k]
                for k in aliases
                if k in artifact.extracted_parameters
            ]
            try:
                values = [Decimal(v) for v in raw]
                valid = bool(values) and all(
                    v.is_finite() and v == Decimal(operand.value) for v in values
                )
            except InvalidOperation:
                valid = False
            if not valid:
                errors.append(
                    f"Named {operand.origin} operand {operand.name} missing/conflicting/wrong"
                )
    if errors:
        dimensions = result.dimensions.model_copy(
            update={
                "arithmetic_correctness": DimensionCheck(
                    status=EvaluationVerdict.FAIL, passed=False, score=0.0, detail="; ".join(errors)
                )
            }
        )
        score = sum(d.score for d in dimensions.__dict__.values()) / 11
        result = result.model_copy(
            update={
                "verdict": EvaluationVerdict.FAIL,
                "task_correct": False,
                "unresolved_semantic": False,
                "dimensions": dimensions,
                "deterministic_component_score": score,
                "failure_modes": tuple(
                    dict.fromkeys(
                        (*result.failure_modes, EvaluationFailureMode.WRONG_REASONING_OR_OPERAND)
                    )
                ),
                "notes": (*result.notes, *errors),
            }
        )
    return result
