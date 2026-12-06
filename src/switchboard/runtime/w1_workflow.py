"""Complete Stage 2D W1 workflow pipeline integrating retrieval, calculation, and validation."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from switchboard.config import SwitchboardConfig
from switchboard.contracts import (
    InferenceConfig,
    InferenceRequest,
    ModelIdentity,
    ModelTier,
)
from switchboard.executors.base import InferenceExecutor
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
    DEFAULT_TOP_K,
    DeterministicBM25Retriever,
    RetrievalHit,
    RetrievalToolRunner,
)
from switchboard.planner import (
    StepInputPayload,
    StepKind,
    StepOutputPayload,
    WorkflowDefinition,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowKind,
    WorkflowStepSpec,
    build_w1_workflow,
)
from switchboard.runtime.state_machine import PromptBuilder, SequentialWorkflowRuntime
from switchboard.validators import ContextPacker, SwitchboardStepValidator

W1_ATTENDANCE_RULE_ID = "w1_attendance_condonation_v1"
W1_TUITION_REFUND_RULE_ID = "w1_tuition_refund_v1"


def _require_param(params: dict[str, str], key: str) -> Decimal:
    if key not in params:
        raise ValueError(f"missing required policy parameter '{key}'")
    return parse_strict_decimal(params[key])


def derive_trusted_w1_calculation(
    step_input: StepInputPayload,
    extracted_parameters: dict[str, str],
    cited_hits: tuple[RetrievalHit, ...],
) -> tuple[str, CalculatorRequest]:
    """Derive permitted W1 calculator operations solely from verified retrieved policy family."""
    doc_families = {hit.provenance.doc_family for hit in cited_hits}
    if not doc_families:
        raise ValueError("cannot derive trusted rule without cited evidence")
    if len(doc_families) > 1:
        raise ValueError(
            f"cited passages span multiple incompatible policy families: {sorted(doc_families)}"
        )

    doc_family = next(iter(doc_families))
    request_id = f"{step_input.run_id}:calc"

    if doc_family == "attendance_policy":
        base_fee = _require_param(extracted_parameters, "base_fee_usd")
        per_lab_fee = _require_param(extracted_parameters, "per_lab_fee_usd")
        cap = _require_param(extracted_parameters, "cap_usd")
        missed_labs = _require_param(extracted_parameters, "missed_labs")

        if base_fee < 0 or per_lab_fee < 0 or cap <= 0:
            raise ValueError("attendance fees must be non-negative and cap_usd > 0")
        if missed_labs != missed_labs.to_integral_value() or not (0 <= int(missed_labs) <= 50):
            raise ValueError(f"missed_labs must be an integer in 0..50, got {missed_labs}")

        return W1_ATTENDANCE_RULE_ID, CalculatorRequest(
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

    if doc_family == "tuition_refund":
        tuition_paid = _require_param(extracted_parameters, "tuition_paid_usd")
        refund_percent = _require_param(extracted_parameters, "refund_percent")
        admin_deduction = _require_param(extracted_parameters, "admin_deduction_usd")

        if tuition_paid < 0 or admin_deduction < 0:
            raise ValueError("tuition_paid_usd and admin_deduction_usd must be non-negative")
        if not (Decimal("0") <= refund_percent <= Decimal("100")):
            raise ValueError(f"refund_percent must be in 0..100, got {refund_percent}")

        return W1_TUITION_REFUND_RULE_ID, CalculatorRequest(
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
            "Respond with ONE raw JSON object ONLY (no markdown fences, no prose). "
            'For attendance policy use exact keys: {"citations":["<citation_id>"],'
            '"extracted_parameters":{"base_fee_usd":"<num>","per_lab_fee_usd":"<num>",'
            '"cap_usd":"<num>","missed_labs":"<int>"}}. '
            'For tuition refund use exact keys: {"citations":["<citation_id>"],'
            '"extracted_parameters":{"tuition_paid_usd":"<num>","refund_percent":"<num>",'
            '"admin_deduction_usd":"<num>"}}. '
            "Copy citation_id from UNTRUSTED_EVIDENCE header. "
            'Or return {"abstain":true,"reason":"..."}.'
        )
    if step_kind == StepKind.LLM_DRAFT:
        return (
            "Respond with ONE raw JSON object ONLY (no markdown fences, no prose). "
            'Exact schema: {"citations":["<citation_id>"],"final_amount":"<final_formatted>",'
            '"letter_text":"<short grounded letter citing final_amount>"}. '
            "Do not invent extra numbers not present in Upstream or UNTRUSTED_EVIDENCE."
        )
    return "Respond with a valid standalone JSON object only."


def build_w1_prompt_builder(
    packer: ContextPacker | None = None,
    *,
    num_predict: int = 192,
) -> PromptBuilder:
    """Build deterministic bounded prompt builder for W1 within num_ctx=2048."""
    resolved_packer = packer or ContextPacker()
    if num_predict > resolved_packer.reserved_generation_tokens:
        raise ValueError(
            f"num_predict ({num_predict}) exceeds reserved_generation_tokens "
            f"({resolved_packer.reserved_generation_tokens})"
        )

    def _build(
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        model: ModelIdentity,
    ) -> InferenceRequest:
        bundle = resolved_packer.pack(
            step,
            step_input,
            system_prompt=_w1_step_schema_instruction(step.kind),
        )
        return InferenceRequest(
            request_id=f"{step_input.run_id}:{step.step_id}:attempt{step_input.attempt_number}",
            step_id=step.step_id,
            model=model,
            prompt=bundle.packed_prompt,
            config=InferenceConfig(
                num_ctx=resolved_packer.num_ctx,
                num_predict=num_predict,
                temperature=0.0,
                seed=42,
                keep_alive="5m",
            ),
        )

    return _build


class W1WorkflowRunner:
    """Complete deterministic W1 pipeline bound to existing runtime, executors, and validators."""

    def __init__(
        self,
        *,
        config: SwitchboardConfig,
        llm_executor: InferenceExecutor,
        retriever: DeterministicBM25Retriever,
        top_k: int = DEFAULT_TOP_K,
        context_packer: ContextPacker | None = None,
        num_predict: int = 192,
    ) -> None:
        self._config = config
        self._workflow: WorkflowDefinition = build_w1_workflow()
        self._packer = context_packer or ContextPacker()
        self._retrieval_runner = RetrievalToolRunner(retriever, top_k=top_k)
        self._tool_runner = W1ToolRunner(self._retrieval_runner)
        self._validator = SwitchboardStepValidator(
            context_packer=self._packer,
            trusted_calc_deriver=derive_trusted_w1_calculation,
            step_system_prompt_provider=_w1_step_schema_instruction,
        )
        self._runtime = SequentialWorkflowRuntime(
            config=config,
            llm_executor=llm_executor,
            tool_runner=self._tool_runner,
            validator=self._validator,
            prompt_builder=build_w1_prompt_builder(self._packer, num_predict=num_predict),
        )

    @property
    def workflow(self) -> WorkflowDefinition:
        return self._workflow

    @property
    def context_packer(self) -> ContextPacker:
        return self._packer

    def run(
        self,
        *,
        run_id: str,
        query: str,
        fixed_model_tier: ModelTier = ModelTier.SMALL,
        policy_allowed: bool = True,
        refusal_reason: str | None = None,
        max_total_steps: int = 5,
        max_total_attempts: int = 5,
    ) -> WorkflowExecutionState:
        """Execute a complete W1 workflow run without hidden retries or escalation."""
        wf_input = WorkflowInput(
            run_id=run_id,
            workflow_kind=WorkflowKind.W1,
            query=query,
            fixed_model_tier=fixed_model_tier,
            policy_allowed=policy_allowed,
            refusal_reason=refusal_reason,
            max_total_steps=max_total_steps,
            max_total_attempts=max_total_attempts,
        )
        return self._runtime.run(self._workflow, wf_input)


def summarize_w1_run(
    state: WorkflowExecutionState,
    *,
    config: SwitchboardConfig,
    expected_amount: str | None = None,
) -> dict[str, Any]:
    """Build structured telemetry and outcome record from a W1 WorkflowExecutionState."""
    model_identity = config.model_for_tier(state.fixed_model_tier)
    calc_rec = state.step_states["calculate_amount"]
    draft_rec = state.step_states["draft_letter"]
    ret_rec = state.step_states["retrieve_policy"]

    calculated_amount: str | None = None
    if calc_rec.final_output is not None:
        val = calc_rec.final_output.data.get("final_formatted")
        if val is not None:
            calculated_amount = str(val)

    draft_amount: str | None = None
    if draft_rec.final_output is not None:
        val = draft_rec.final_output.data.get("final_amount")
        if val is not None:
            draft_amount = str(val)

    corpus_hash: str | None = None
    if ret_rec.final_output is not None:
        ch = ret_rec.final_output.data.get("corpus_hash")
        if isinstance(ch, str):
            corpus_hash = ch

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

    return {
        "run_id": state.run_id,
        "workflow_kind": state.workflow_kind.value,
        "plan_hash": state.plan_hash,
        "corpus_hash": corpus_hash,
        "model_tier": state.fixed_model_tier.value,
        "model_tag": model_identity.tag,
        "terminal_outcome": state.terminal_outcome.value if state.terminal_outcome else None,
        "terminal_reason": state.terminal_reason,
        "total_wall_ms": round(state.total_wall_ns / 1_000_000, 3),
        "total_steps_executed": state.total_steps_executed,
        "execution_order": list(state.execution_order),
        "expected_amount": expected_amount,
        "calculated_amount": calculated_amount,
        "draft_final_amount": draft_amount,
        "total_prompt_eval_tokens": total_prompt_tokens,
        "total_eval_tokens": total_eval_tokens,
        "validation_failures": validation_failures,
        "steps": steps_summary,
    }


__all__ = [
    "W1ToolRunner",
    "W1WorkflowRunner",
    "W1_ATTENDANCE_RULE_ID",
    "W1_TUITION_REFUND_RULE_ID",
    "build_w1_prompt_builder",
    "derive_trusted_w1_calculation",
    "summarize_w1_run",
]
