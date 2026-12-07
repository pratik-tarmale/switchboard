"""Unified Stage 2 entry point and workflow runner eliminating W1/W2 duplication."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from switchboard.config import SwitchboardConfig
from switchboard.contracts import (
    InferenceConfig,
    InferenceRequest,
    ModelIdentity,
    ModelTier,
    RoutingStrategyId,
)
from switchboard.executors.base import InferenceExecutor
from switchboard.executors.retrieval import (
    DEFAULT_TOP_K,
    DeterministicBM25Retriever,
    RetrievalToolRunner,
)
from switchboard.planner import (
    MAX_WORKFLOW_STEPS,
    StepInputPayload,
    StepKind,
    WorkflowDefinition,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowKind,
    WorkflowStepSpec,
    build_w1_workflow,
    build_w2_workflow,
)
from switchboard.policy import evaluate_query_policy
from switchboard.router.contracts import StepRouter
from switchboard.runtime._telemetry import collect_step_telemetry
from switchboard.runtime.state_machine import (
    PromptBuilder,
    SequentialWorkflowRuntime,
    ToolStepRunner,
)
from switchboard.runtime.w1_workflow import (
    W1ToolRunner,
    _w1_step_schema_instruction,
    derive_trusted_w1_calculation,
)
from switchboard.runtime.w2_workflow import (
    W2ToolRunner,
    _w2_step_schema_instruction,
)
from switchboard.storage.sqlite import SQLiteCheckpointStore, WorkflowCheckpoint
from switchboard.validators import ContextPacker, SwitchboardStepValidator


@dataclass(frozen=True)
class WorkflowProfile:
    """Declarative workflow wiring profile shared across W1 and W2."""

    workflow_kind: WorkflowKind
    build_definition: Callable[[], WorkflowDefinition]
    step_instruction_fn: Callable[[StepKind], str]
    build_tool_runner: Callable[[RetrievalToolRunner], ToolStepRunner]
    build_validator: Callable[
        [ContextPacker, Callable[[StepKind], str]],
        SwitchboardStepValidator,
    ]
    default_max_steps: int
    default_max_attempts: int


def _build_w1_validator(
    packer: ContextPacker,
    instruction_fn: Callable[[StepKind], str],
) -> SwitchboardStepValidator:
    return SwitchboardStepValidator(
        context_packer=packer,
        trusted_calc_deriver=derive_trusted_w1_calculation,
        step_system_prompt_provider=instruction_fn,
    )


def _build_w2_validator(
    packer: ContextPacker,
    instruction_fn: Callable[[StepKind], str],
) -> SwitchboardStepValidator:
    return SwitchboardStepValidator(
        context_packer=packer,
        step_system_prompt_provider=instruction_fn,
    )


WORKFLOW_PROFILES: dict[WorkflowKind, WorkflowProfile] = {
    WorkflowKind.W1: WorkflowProfile(
        workflow_kind=WorkflowKind.W1,
        build_definition=build_w1_workflow,
        step_instruction_fn=_w1_step_schema_instruction,
        build_tool_runner=W1ToolRunner,
        build_validator=_build_w1_validator,
        default_max_steps=5,
        default_max_attempts=7,
    ),
    WorkflowKind.W2: WorkflowProfile(
        workflow_kind=WorkflowKind.W2,
        build_definition=build_w2_workflow,
        step_instruction_fn=_w2_step_schema_instruction,
        build_tool_runner=W2ToolRunner,
        build_validator=_build_w2_validator,
        default_max_steps=4,
        default_max_attempts=6,
    ),
}


def build_workflow_prompt_builder(
    workflow_kind: WorkflowKind,
    packer: ContextPacker | None = None,
    *,
    num_predict: int = 192,
    response_format: Literal["json"] | dict[str, Any] | None = "json",
) -> PromptBuilder:
    """Build deterministic bounded prompt builder for ``W1`` or ``W2`` within ``num_ctx=2048``."""
    profile = WORKFLOW_PROFILES[workflow_kind]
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
            system_prompt=profile.step_instruction_fn(step.kind),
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
                response_format=response_format,
            ),
        )

    return _build


class SwitchboardWorkflowRunner:
    """Unified deterministic runner executing W1 or W2 over shared runtime components."""

    def __init__(
        self,
        *,
        workflow_kind: WorkflowKind,
        config: SwitchboardConfig,
        llm_executor: InferenceExecutor,
        retriever: DeterministicBM25Retriever,
        top_k: int = DEFAULT_TOP_K,
        context_packer: ContextPacker | None = None,
        num_predict: int = 192,
        response_format: Literal["json"] | dict[str, Any] | None = "json",
        router: StepRouter | None = None,
    ) -> None:
        self._profile = WORKFLOW_PROFILES[workflow_kind]
        self._config = config
        self._router = router
        self._workflow = self._profile.build_definition()
        self._packer = context_packer or ContextPacker()
        self._retriever = retriever
        self._retrieval_runner = RetrievalToolRunner(retriever, top_k=top_k)
        self._tool_runner = self._profile.build_tool_runner(self._retrieval_runner)
        self._validator = self._profile.build_validator(
            self._packer,
            self._profile.step_instruction_fn,
        )
        self._runtime = SequentialWorkflowRuntime(
            config=config,
            llm_executor=llm_executor,
            tool_runner=self._tool_runner,
            validator=self._validator,
            prompt_builder=build_workflow_prompt_builder(
                workflow_kind,
                self._packer,
                num_predict=num_predict,
                response_format=response_format,
            ),
            router=router,
        )

    @property
    def workflow_kind(self) -> WorkflowKind:
        return self._profile.workflow_kind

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
        fixed_model_tier: ModelTier | None = None,
        routing_strategy: RoutingStrategyId | None = None,
        policy_allowed: bool = True,
        refusal_reason: str | None = None,
        max_total_steps: int | None = None,
        max_total_attempts: int | None = None,
        max_escalations: int | None = None,
        max_total_latency_ms: float | None = None,
        reserved_latency_ms: float | None = None,
        checkpoint_store: SQLiteCheckpointStore | None = None,
        resume: bool = False,
        on_checkpoint_saved: Callable[[WorkflowCheckpoint], None] | None = None,
        enforce_policy_gateway: bool = True,
    ) -> WorkflowExecutionState:
        """Execute ``W1`` or ``W2`` sequentially under fixed tier or routing strategy."""
        effective_policy_allowed = policy_allowed
        effective_refusal_reason = refusal_reason
        effective_query = query
        if enforce_policy_gateway:
            decision = evaluate_query_policy(
                query,
                caller_policy_allowed=policy_allowed,
                caller_refusal_reason=refusal_reason,
            )
            effective_policy_allowed = decision.allowed
            if not decision.allowed:
                effective_refusal_reason = decision.reason
                sanitized_q = "".join(ch for ch in query[:4096] if ord(ch) >= 32 or ch in "\t\n\r")
                effective_query = sanitized_q.strip()[:4096] or "[REFUSED_EMPTY_QUERY]"
        effective_strategy = (
            routing_strategy
            if routing_strategy is not None
            else (self._router.strategy_id if self._router is not None else None)
        )
        wf_input = WorkflowInput(
            run_id=run_id,
            workflow_kind=self._profile.workflow_kind,
            query=effective_query,
            routing_strategy=effective_strategy,
            fixed_model_tier=fixed_model_tier,
            policy_allowed=effective_policy_allowed,
            refusal_reason=effective_refusal_reason,
            max_total_steps=(
                self._profile.default_max_steps if max_total_steps is None else max_total_steps
            ),
            max_total_attempts=(
                self._profile.default_max_attempts
                if max_total_attempts is None
                else max_total_attempts
            ),
            max_escalations=(MAX_WORKFLOW_STEPS if max_escalations is None else max_escalations),
            max_total_latency_ms=(
                120_000.0 if max_total_latency_ms is None else max_total_latency_ms
            ),
            reserved_latency_ms=(0.0 if reserved_latency_ms is None else reserved_latency_ms),
        )
        corpus_hash = self._retriever.corpus.corpus_hash if self._retriever is not None else None
        return self._runtime.run(
            self._workflow,
            wf_input,
            checkpoint_store=checkpoint_store,
            resume=resume,
            corpus_hash=corpus_hash,
            on_checkpoint_saved=on_checkpoint_saved,
        )


def summarize_workflow_run(
    state: WorkflowExecutionState,
    *,
    config: SwitchboardConfig,
    expected_amount: str | None = None,
) -> dict[str, Any]:
    """Summarize telemetry, outcomes, routing decisions, and workflow outputs for W1 or W2."""
    routing_decisions = [
        attempt.routing_decision.model_dump(mode="json")
        for step_id in state.execution_order
        for attempt in state.step_states[step_id].attempts
        if attempt.routing_decision is not None
    ]
    if state.fixed_model_tier is not None:
        model_tier_label: str = state.fixed_model_tier.value
        model_tag: str | None = config.model_for_tier(state.fixed_model_tier).tag
    elif state.routing_strategy == RoutingStrategyId.F:
        if routing_decisions:
            chosen_tier = ModelTier(routing_decisions[0]["selected_tier"])
            model_tier_label = chosen_tier.value
            model_tag = config.model_for_tier(chosen_tier).tag
        else:
            model_tier_label = "unselected"
            model_tag = None
    else:
        model_tier_label = "mixed"
        model_tag = None
    steps_summary, total_prompt_tokens, total_eval_tokens, validation_failures = (
        collect_step_telemetry(state)
    )
    cost_selections = [
        attempt.cost_summary
        for step_id in state.execution_order
        for attempt in state.step_states[step_id].attempts
        if attempt.cost_summary is not None
    ]
    total_resource_guard_ns = 0
    total_eviction_ns = 0
    eviction_count = 0
    cold_load_count = 0
    for rec in state.step_states.values():
        for attempt in rec.attempts:
            inf = attempt.inference_result
            if inf is None:
                continue
            if (
                inf.residency_before.status.value == "not_resident"
                and inf.status.value == "succeeded"
            ):
                cold_load_count += 1
            if inf.overhead is not None:
                total_resource_guard_ns += inf.overhead.resource_guard_ns or 0
                total_eviction_ns += (inf.overhead.eviction_ns or 0) + (
                    inf.overhead.eviction_verify_ns or 0
                )
                eviction_count += len(inf.overhead.evicted_model_tags)

    ret_step_id = (
        "retrieve_policy" if state.workflow_kind == WorkflowKind.W1 else "retrieve_passages"
    )
    ret_rec = state.step_states[ret_step_id]
    corpus_hash: str | None = None
    if ret_rec.final_output is not None:
        ch = ret_rec.final_output.data.get("corpus_hash")
        if isinstance(ch, str):
            corpus_hash = ch

    base: dict[str, Any] = {
        "run_id": state.run_id,
        "workflow_kind": state.workflow_kind.value,
        "plan_hash": state.plan_hash,
        "corpus_hash": corpus_hash,
        "routing_strategy": (
            state.routing_strategy.value if state.routing_strategy is not None else None
        ),
        "model_tier": model_tier_label,
        "model_tag": model_tag,
        "terminal_outcome": state.terminal_outcome.value if state.terminal_outcome else None,
        "terminal_reason": state.terminal_reason,
        "total_wall_ms": round(state.total_wall_ns / 1_000_000, 3),
        "total_routing_wall_ns": state.total_routing_wall_ns,
        "total_routing_wall_ms": round(state.total_routing_wall_ns / 1_000_000, 3),
        "total_resource_guard_ms": round(total_resource_guard_ns / 1_000_000, 3),
        "total_eviction_ms": round(total_eviction_ns / 1_000_000, 3),
        "eviction_count": eviction_count,
        "cold_load_count": cold_load_count,
        "routing_decisions": routing_decisions,
        "cost_selections": cost_selections,
        "total_escalations": state.total_escalations,
        "total_attempts": sum(len(rec.attempts) for rec in state.step_states.values()),
        "total_steps_executed": state.total_steps_executed,
        "execution_order": list(state.execution_order),
        "total_prompt_eval_tokens": total_prompt_tokens,
        "total_eval_tokens": total_eval_tokens,
        "validation_failures": validation_failures,
        "steps": steps_summary,
    }

    if state.workflow_kind == WorkflowKind.W1:
        calc_rec = state.step_states["calculate_amount"]
        draft_rec = state.step_states["draft_letter"]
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
        base.update(
            {
                "expected_amount": expected_amount,
                "calculated_amount": calculated_amount,
                "draft_final_amount": draft_amount,
            }
        )
    else:
        qa_rec = state.step_states["answer_with_citations"]
        sum_rec = state.step_states["structured_summary"]
        val_rec = state.step_states["validate_summary"]
        answer_text: str | None = None
        if qa_rec.final_output is not None and isinstance(
            qa_rec.final_output.data.get("answer"), str
        ):
            answer_text = str(qa_rec.final_output.data["answer"])
        summary_text: str | None = None
        key_points: list[str] = []
        if sum_rec.final_output is not None:
            s = sum_rec.final_output.data.get("summary")
            if isinstance(s, str):
                summary_text = s
            kps = sum_rec.final_output.data.get("key_points")
            if isinstance(kps, list):
                key_points = [str(item) for item in kps]
        verified_citations: list[str] = []
        if val_rec.final_output is not None:
            vc = val_rec.final_output.data.get("verified_citations")
            if isinstance(vc, list):
                verified_citations = [str(c) for c in vc]
        base.update(
            {
                "answer": answer_text,
                "summary": summary_text,
                "key_points": key_points,
                "verified_citations": verified_citations,
                "entailment_proven": False,
            }
        )

    return base


def execute_workflow(
    *,
    workflow_kind: WorkflowKind,
    run_id: str,
    query: str,
    config: SwitchboardConfig,
    llm_executor: InferenceExecutor,
    retriever: DeterministicBM25Retriever,
    fixed_model_tier: ModelTier | None = None,
    routing_strategy: RoutingStrategyId | None = None,
    router: StepRouter | None = None,
    policy_allowed: bool = True,
    refusal_reason: str | None = None,
    max_total_steps: int | None = None,
    max_total_attempts: int | None = None,
    max_escalations: int | None = None,
    max_total_latency_ms: float | None = None,
    reserved_latency_ms: float | None = None,
    top_k: int = DEFAULT_TOP_K,
    context_packer: ContextPacker | None = None,
    num_predict: int = 192,
    response_format: Literal["json"] | dict[str, Any] | None = "json",
    expected_amount: str | None = None,
    checkpoint_store: SQLiteCheckpointStore | None = None,
    resume: bool = False,
    on_checkpoint_saved: Callable[[WorkflowCheckpoint], None] | None = None,
    enforce_policy_gateway: bool = True,
) -> tuple[WorkflowExecutionState, dict[str, Any]]:
    """Unified single entry point to run and summarize either W1 or W2."""
    runner = SwitchboardWorkflowRunner(
        workflow_kind=workflow_kind,
        config=config,
        llm_executor=llm_executor,
        retriever=retriever,
        top_k=top_k,
        context_packer=context_packer,
        num_predict=num_predict,
        response_format=response_format,
        router=router,
    )
    state = runner.run(
        run_id=run_id,
        query=query,
        fixed_model_tier=fixed_model_tier,
        routing_strategy=routing_strategy,
        policy_allowed=policy_allowed,
        refusal_reason=refusal_reason,
        max_total_steps=max_total_steps,
        max_total_attempts=max_total_attempts,
        max_escalations=max_escalations,
        max_total_latency_ms=max_total_latency_ms,
        reserved_latency_ms=reserved_latency_ms,
        checkpoint_store=checkpoint_store,
        resume=resume,
        on_checkpoint_saved=on_checkpoint_saved,
        enforce_policy_gateway=enforce_policy_gateway,
    )
    summary = summarize_workflow_run(
        state,
        config=config,
        expected_amount=expected_amount,
    )
    return state, summary


class W1WorkflowRunner(SwitchboardWorkflowRunner):
    """Convenience runner preconfigured for WorkflowKind.W1."""

    def __init__(
        self,
        *,
        config: SwitchboardConfig,
        llm_executor: InferenceExecutor,
        retriever: DeterministicBM25Retriever,
        top_k: int = DEFAULT_TOP_K,
        context_packer: ContextPacker | None = None,
        num_predict: int = 192,
        response_format: Literal["json"] | dict[str, Any] | None = "json",
        router: StepRouter | None = None,
    ) -> None:
        super().__init__(
            workflow_kind=WorkflowKind.W1,
            config=config,
            llm_executor=llm_executor,
            retriever=retriever,
            top_k=top_k,
            context_packer=context_packer,
            num_predict=num_predict,
            response_format=response_format,
            router=router,
        )


class W2WorkflowRunner(SwitchboardWorkflowRunner):
    """Convenience runner preconfigured for WorkflowKind.W2."""

    def __init__(
        self,
        *,
        config: SwitchboardConfig,
        llm_executor: InferenceExecutor,
        retriever: DeterministicBM25Retriever,
        top_k: int = DEFAULT_TOP_K,
        context_packer: ContextPacker | None = None,
        num_predict: int = 192,
        response_format: Literal["json"] | dict[str, Any] | None = "json",
        router: StepRouter | None = None,
    ) -> None:
        super().__init__(
            workflow_kind=WorkflowKind.W2,
            config=config,
            llm_executor=llm_executor,
            retriever=retriever,
            top_k=top_k,
            context_packer=context_packer,
            num_predict=num_predict,
            response_format=response_format,
            router=router,
        )


def build_w1_prompt_builder(
    packer: ContextPacker | None = None,
    *,
    num_predict: int = 192,
    response_format: Literal["json"] | dict[str, Any] | None = "json",
) -> PromptBuilder:
    """Build bounded prompt builder for W1."""
    return build_workflow_prompt_builder(
        WorkflowKind.W1,
        packer,
        num_predict=num_predict,
        response_format=response_format,
    )


def build_w2_prompt_builder(
    packer: ContextPacker | None = None,
    *,
    num_predict: int = 192,
    response_format: Literal["json"] | dict[str, Any] | None = "json",
) -> PromptBuilder:
    """Build bounded prompt builder for W2."""
    return build_workflow_prompt_builder(
        WorkflowKind.W2,
        packer,
        num_predict=num_predict,
        response_format=response_format,
    )


def summarize_w1_run(
    state: WorkflowExecutionState,
    *,
    config: SwitchboardConfig,
    expected_amount: str | None = None,
) -> dict[str, Any]:
    """Summarize a W1 WorkflowExecutionState via ``summarize_workflow_run``."""
    return summarize_workflow_run(state, config=config, expected_amount=expected_amount)


def summarize_w2_run(
    state: WorkflowExecutionState,
    *,
    config: SwitchboardConfig,
) -> dict[str, Any]:
    """Summarize a W2 WorkflowExecutionState via ``summarize_workflow_run``."""
    return summarize_workflow_run(state, config=config)


__all__ = [
    "SwitchboardWorkflowRunner",
    "W1WorkflowRunner",
    "W2WorkflowRunner",
    "WORKFLOW_PROFILES",
    "WorkflowProfile",
    "build_w1_prompt_builder",
    "build_w2_prompt_builder",
    "build_workflow_prompt_builder",
    "execute_workflow",
    "summarize_w1_run",
    "summarize_w2_run",
    "summarize_workflow_run",
]
