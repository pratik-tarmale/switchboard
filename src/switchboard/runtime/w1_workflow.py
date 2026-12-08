"""Complete Stage 2D W1 workflow pipeline integrating retrieval, calculation, and validation."""

from __future__ import annotations

import hashlib
from decimal import Decimal

from switchboard.executors.calculator import (
    CalculatorOperation,
    CalculatorRequest,
    CalculatorStep,
    LiteralOperand,
    RoundingMode,
    StepOperandRef,
    parse_strict_decimal,
    safe_calculate,
)
from switchboard.executors.retrieval import (
    RetrievalHit,
    RetrievalToolRunner,
)
from switchboard.planner import (
    StepInputPayload,
    StepKind,
    StepOutputPayload,
    WorkflowStepSpec,
)

W1_ATTENDANCE_RULE_ID = "w1_attendance_condonation_v1"
W1_TUITION_REFUND_RULE_ID = "w1_tuition_refund_v1"
W1_CAPPED_UNIT_RULE_ID = "w1_capped_unit_assessment_v1"
W1_PERCENT_DEDUCTION_RULE_ID = "w1_percent_deduction_v1"


def _require_param(params: dict[str, str], key: str, *aliases: str) -> Decimal:
    values = [parse_strict_decimal(params[k]) for k in (key, *aliases) if k in params]
    if values:
        if any(value != values[0] for value in values):
            raise ValueError(f"conflicting aliases for policy parameter '{key}'")
        return values[0]
    raise ValueError(f"missing required policy parameter '{key}'")


def _looks_like_capped_unit_clause(text: str) -> bool:
    low = text.lower()
    has_rate = "per " in low
    has_cap = any(m in low for m in ("capped at", "cannot exceed", "maximum charge", "max charge"))
    return has_rate and has_cap


def _looks_like_percent_deduction_clause(text: str) -> bool:
    low = text.lower()
    has_pct = "percent" in low or "%" in low
    has_refund = any(m in low for m in ("refund", "deduct", "deduction", "rebate", "withdrawal"))
    return has_pct and has_refund


def _build_capped_unit_request(
    *,
    request_id: str,
    extracted_parameters: dict[str, str],
) -> CalculatorRequest:
    base_fee = _require_param(extracted_parameters, "base_fee_usd", "base")
    per_lab_fee = _require_param(
        extracted_parameters,
        "per_lab_fee_usd",
        "per_unit_fee_usd",
        "per_session_fee_usd",
        "unit_fee_usd",
        "unit",
    )
    cap = _require_param(extracted_parameters, "cap_usd", "cap")
    missed_labs = _require_param(
        extracted_parameters,
        "missed_labs",
        "unit_count",
        "sessions",
        "supervised_sessions",
        "session_count",
        "units",
        "hours",
        "count",
        "n",
    )

    if base_fee < 0 or per_lab_fee < 0 or cap <= 0:
        raise ValueError("attendance/assessment fees must be non-negative and cap_usd > 0")
    if missed_labs != missed_labs.to_integral_value() or not (0 <= int(missed_labs) <= 50):
        raise ValueError(f"missed_labs must be an integer in 0..50, got {missed_labs}")

    return CalculatorRequest(
        request_id=request_id,
        steps=(
            CalculatorStep(
                step_id="lab_total",
                operation=CalculatorOperation.MULTIPLY,
                operands=(
                    LiteralOperand(value=per_lab_fee),
                    LiteralOperand(value=missed_labs),
                ),
                decimal_places=2,
                rounding=RoundingMode.HALF_UP,
            ),
            CalculatorStep(
                step_id="subtotal",
                operation=CalculatorOperation.ADD,
                operands=(
                    StepOperandRef(ref_step_id="lab_total"),
                    LiteralOperand(value=base_fee),
                ),
                decimal_places=2,
                rounding=RoundingMode.HALF_UP,
            ),
            CalculatorStep(
                step_id="capped_total",
                operation=CalculatorOperation.MIN,
                operands=(
                    StepOperandRef(ref_step_id="subtotal"),
                    LiteralOperand(value=cap),
                ),
                decimal_places=2,
                rounding=RoundingMode.HALF_UP,
            ),
        ),
    )


def _build_percent_deduction_request(
    *,
    request_id: str,
    extracted_parameters: dict[str, str],
) -> CalculatorRequest:
    tuition_paid = _require_param(
        extracted_parameters, "tuition_paid_usd", "gross_amount_usd", "base_amount"
    )
    refund_percent = _require_param(extracted_parameters, "refund_percent", "rate", "percent")
    admin_deduction = _require_param(
        extracted_parameters, "admin_deduction_usd", "deduction_usd", "fee"
    )

    if tuition_paid < 0 or admin_deduction < 0:
        raise ValueError("tuition_paid_usd and admin_deduction_usd must be non-negative")
    if not (Decimal("0") <= refund_percent <= Decimal("100")):
        raise ValueError(f"refund_percent must be in 0..100, got {refund_percent}")

    return CalculatorRequest(
        request_id=request_id,
        steps=(
            CalculatorStep(
                step_id="gross_refund",
                operation=CalculatorOperation.PERCENTAGE_OF,
                operands=(
                    LiteralOperand(value=tuition_paid),
                    LiteralOperand(value=refund_percent),
                ),
                decimal_places=2,
                rounding=RoundingMode.HALF_UP,
            ),
            CalculatorStep(
                step_id="net_refund",
                operation=CalculatorOperation.SUBTRACT,
                operands=(
                    StepOperandRef(ref_step_id="gross_refund"),
                    LiteralOperand(value=admin_deduction),
                ),
                decimal_places=2,
                rounding=RoundingMode.HALF_UP,
            ),
            CalculatorStep(
                step_id="floored_refund",
                operation=CalculatorOperation.MAX,
                operands=(
                    StepOperandRef(ref_step_id="net_refund"),
                    LiteralOperand(value=Decimal("0.00")),
                ),
                decimal_places=2,
                rounding=RoundingMode.HALF_UP,
            ),
        ),
    )


def derive_trusted_w1_calculation(
    step_input: StepInputPayload,
    extracted_parameters: dict[str, str],
    cited_hits: tuple[RetrievalHit, ...],
) -> tuple[str, CalculatorRequest]:
    """Derive permitted W1 calculator operations solely from verified retrieved policy clauses."""
    doc_families = {hit.provenance.doc_family for hit in cited_hits}
    if not doc_families:
        raise ValueError("cannot derive trusted rule without cited evidence")
    if len(doc_families) > 1:
        raise ValueError(
            f"cited passages span multiple incompatible policy families: {sorted(doc_families)}"
        )

    doc_family = next(iter(doc_families))
    request_id = f"{step_input.run_id}:calc"
    if len(request_id) > 64:
        request_id = hashlib.sha256(request_id.encode("utf-8")).hexdigest()

    if doc_family == "attendance_policy":
        return W1_ATTENDANCE_RULE_ID, _build_capped_unit_request(
            request_id=request_id,
            extracted_parameters=extracted_parameters,
        )

    if doc_family == "tuition_refund":
        return W1_TUITION_REFUND_RULE_ID, _build_percent_deduction_request(
            request_id=request_id,
            extracted_parameters=extracted_parameters,
        )

    cited_text = " ".join(hit.text for hit in cited_hits)
    if _looks_like_capped_unit_clause(cited_text):
        return W1_CAPPED_UNIT_RULE_ID, _build_capped_unit_request(
            request_id=request_id,
            extracted_parameters=extracted_parameters,
        )
    if _looks_like_percent_deduction_clause(cited_text):
        return W1_PERCENT_DEDUCTION_RULE_ID, _build_percent_deduction_request(
            request_id=request_id,
            extracted_parameters=extracted_parameters,
        )

    raise ValueError(f"no trusted W1 calculation rule registered for doc_family='{doc_family}'")


class W1ToolRunner:
    """Trusted non-LLM ToolStepRunner for complete W1 execution."""

    def __init__(self, retrieval_runner: RetrievalToolRunner) -> None:
        self._retrieval_runner = retrieval_runner

    def run_step(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
    ) -> StepOutputPayload:
        """Execute RETRIEVAL, trusted CALCULATOR, or deterministic VALIDATE steps."""
        if step.kind == StepKind.RETRIEVAL:
            return self._retrieval_runner.run_step(step, step_input)

        if step.kind == StepKind.CALCULATOR:
            extract_data = step_input.upstream_outputs["extract_thresholds"]["data"]
            trusted_rule_id = extract_data.get("trusted_rule_id")
            if not isinstance(trusted_rule_id, str) or not trusted_rule_id:
                raise ValueError("Missing trusted_rule_id; refusing untrusted calculator input.")
            calc_req = CalculatorRequest.model_validate(extract_data["calculator_request"])
            calc_res = safe_calculate(calc_req)
            return StepOutputPayload(
                step_id=step.step_id,
                step_kind=step.kind,
                data=calc_res.model_dump(mode="json"),
            )

        if step.kind == StepKind.VALIDATE:
            extract_data = step_input.upstream_outputs["extract_thresholds"]["data"]
            calc_data = step_input.upstream_outputs["calculate_amount"]["data"]
            draft_data = step_input.upstream_outputs["draft_letter"]["data"]
            if calc_data.get("ok") is not True:
                raise ValueError("Cannot validate W1 letter when calculate_amount failed.")
            calc_req = CalculatorRequest.model_validate(extract_data["calculator_request"])
            recomputed = safe_calculate(calc_req)
            if not recomputed.ok or recomputed.final_formatted != calc_data.get("final_formatted"):
                raise ValueError("Independent W1 final calculation recomputation mismatch.")
            return StepOutputPayload(
                step_id=step.step_id,
                step_kind=step.kind,
                data={
                    "trusted_rule_id": extract_data.get("trusted_rule_id"),
                    "final_formatted": calc_data.get("final_formatted"),
                    "draft_final_amount": draft_data.get("final_amount"),
                    "citations": draft_data.get("citations", []),
                },
            )

        raise ValueError(f"W1ToolRunner does not handle step kind: {step.kind.value}")


def _w1_step_schema_instruction(step_kind: StepKind) -> str:
    if step_kind == StepKind.LLM_EXTRACT:
        return (
            "Respond with ONE raw JSON object ONLY (no fences/prose). "
            'Capped/attendance fee: {"citations":["<citation_id>"],'
            '"extracted_parameters":{"base_fee_usd":"<num>","per_lab_fee_usd":"<num>",'
            '"cap_usd":"<num>","missed_labs":"<int>"}}. '
            'Refund: {"citations":["<citation_id>"],'
            '"extracted_parameters":{"tuition_paid_usd":"<num>","refund_percent":"<0_to_100>",'
            '"admin_deduction_usd":"<num>"}}. '
            "Cite supporting passage only; skip distractors/notes. "
            'Or {"abstain":true,"reason":"..."}.'
        )
    if step_kind == StepKind.LLM_DRAFT:
        return (
            "Respond with ONE raw JSON object ONLY (no fences/prose). "
            'Schema: {"citations":["<citation_id>"],"final_amount":"<final_formatted>",'
            '"letter_text":"<short letter stating final_amount>"}. '
            "Cite supporting passage(s) only; omit numbers absent from Upstream/evidence."
        )
    return "Respond with a valid standalone JSON object only."


__all__ = [
    "W1ToolRunner",
    "W1_ATTENDANCE_RULE_ID",
    "W1_CAPPED_UNIT_RULE_ID",
    "W1_PERCENT_DEDUCTION_RULE_ID",
    "W1_TUITION_REFUND_RULE_ID",
    "derive_trusted_w1_calculation",
]
