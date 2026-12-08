"""Unified Stage 6B dev-only W1/W2 benchmark task adapter across Strategies A-F."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from bench.dataset.loader import (
    development_corpus,
    load_runtime_inputs,
    router_visible_request,
)
from bench.dataset.schema import RuntimeTask
from bench.eval.schema import BenchmarkRunArtifact

from switchboard.config import SwitchboardConfig
from switchboard.contracts import ExecutionStatus, RoutingStrategyId
from switchboard.executors.base import InferenceExecutor
from switchboard.executors.retrieval import CorpusDocument, DeterministicBM25Retriever
from switchboard.planner import WorkflowExecutionState, WorkflowKind
from switchboard.router import (
    AdaptiveCostModel,
    CostPolicy,
    RecoveryPolicyMode,
    StepRouter,
    build_router,
    load_quality_calibrations,
    stage0_p1_timings,
)
from switchboard.runtime.pipeline import SwitchboardWorkflowRunner, summarize_workflow_run

BENCHMARK_TOP_K = 4
StrategyVariant = Literal["A", "B", "C", "D", "E", "E_noesc", "F"]


def build_strategy_router(
    strategy_variant: StrategyVariant,
    *,
    cost_model: AdaptiveCostModel | None = None,
) -> tuple[RoutingStrategyId, StepRouter, int | None]:
    """Construct the matched router and escalation ceiling for a strategy variant."""
    if strategy_variant == "A":
        return RoutingStrategyId.A, build_router(RoutingStrategyId.A), None
    if strategy_variant == "B":
        return RoutingStrategyId.B, build_router(RoutingStrategyId.B), None
    if strategy_variant == "C":
        return RoutingStrategyId.C, build_router(RoutingStrategyId.C), None
    if strategy_variant == "D":
        return RoutingStrategyId.D, build_router(RoutingStrategyId.D), None
    if cost_model is None:
        raise ValueError(
            f"Strategy {strategy_variant} requires a development calibration cost_model."
        )
    if strategy_variant == "E":
        return RoutingStrategyId.E, build_router(RoutingStrategyId.E, cost_model=cost_model), None
    if strategy_variant == "E_noesc":
        return (
            RoutingStrategyId.E,
            build_router(RoutingStrategyId.E, cost_model=cost_model, max_escalations=0),
            0,
        )
    if strategy_variant == "F":
        return RoutingStrategyId.F, build_router(RoutingStrategyId.F, cost_model=cost_model), 0
    raise ValueError(f"Unsupported strategy_variant: {strategy_variant!r}")


def state_to_benchmark_artifact(
    *,
    state: WorkflowExecutionState,
    summary: dict[str, Any],
    task: RuntimeTask,
    strategy_variant: str,
    regime: str,
) -> BenchmarkRunArtifact:
    """Convert completed runtime execution state & summary into an isolated eval artifact."""
    terminal_outcome = str(summary.get("terminal_outcome") or "FAILED")
    terminal_reason = summary.get("terminal_reason")

    infra_error: str | None = None
    malformed_output = False
    for rec in state.step_states.values():
        for attempt in rec.attempts:
            inf = attempt.inference_result
            if inf is not None and inf.status != ExecutionStatus.SUCCEEDED:
                infra_error = inf.error.message if inf.error is not None else inf.status.value
    if (
        terminal_outcome == "FAILED"
        and infra_error is None
        and len(summary.get("validation_failures") or ()) > 0
    ):
        malformed_output = True

    executed_tools: list[Literal["retrieval", "calculator"]] = []
    ret_step_id = "retrieve_policy" if task.workflow == "W1" else "retrieve_passages"
    ret_state = state.step_states.get(ret_step_id)
    if ret_state is not None and (ret_state.attempts or ret_state.final_output is not None):
        executed_tools.append("retrieval")
    if task.workflow == "W1":
        calc_state = state.step_states.get("calculate_amount")
        if calc_state is not None and (calc_state.attempts or calc_state.final_output is not None):
            executed_tools.append("calculator")

    cited_ids: list[str] = []
    verified_hashes: dict[str, str] = {}
    extracted_parameters: dict[str, str] = {}
    answer_text = ""
    summary_text = ""
    key_points: tuple[str, ...] = ()
    calculated_amount: str | None = None
    draft_final_amount: str | None = None

    for rec in state.step_states.values():
        if rec.final_output is None:
            continue
        data = rec.final_output.data
        hashes = data.get("verified_evidence_hashes")
        if isinstance(hashes, dict):
            for cid, digest in hashes.items():
                verified_hashes[str(cid)] = str(digest)

    if task.workflow == "W1":
        ext_state = state.step_states.get("extract_thresholds")
        if ext_state and ext_state.final_output is not None:
            raw_params = ext_state.final_output.data.get("extracted_parameters") or {}
            extracted_parameters = {str(k): str(v) for k, v in raw_params.items()}
            for cid in ext_state.final_output.data.get("citations") or ():
                if str(cid) not in cited_ids:
                    cited_ids.append(str(cid))
        calc_state = state.step_states.get("calculate_amount")
        if calc_state and calc_state.final_output is not None:
            val = calc_state.final_output.data.get("final_formatted")
            if val is not None:
                calculated_amount = str(val)
        draft_state = state.step_states.get("draft_letter")
        if draft_state and draft_state.final_output is not None:
            ddata = draft_state.final_output.data
            if isinstance(ddata.get("letter_text"), str):
                answer_text = ddata["letter_text"]
            if ddata.get("final_amount") is not None:
                draft_final_amount = str(ddata["final_amount"])
            draft_cits = ddata.get("citations") or ()
            if draft_cits:
                cited_ids = [str(cid) for cid in draft_cits]
    else:
        qa_state = state.step_states.get("answer_with_citations")
        if qa_state and qa_state.final_output is not None:
            qdata = qa_state.final_output.data
            if isinstance(qdata.get("answer"), str):
                answer_text = qdata["answer"]
            for cid in qdata.get("citations") or ():
                if str(cid) not in cited_ids:
                    cited_ids.append(str(cid))
        sum_state = state.step_states.get("structured_summary")
        if sum_state and sum_state.final_output is not None:
            sdata = sum_state.final_output.data
            if isinstance(sdata.get("summary"), str):
                summary_text = sdata["summary"]
            if isinstance(sdata.get("key_points"), list):
                key_points = tuple(str(kp) for kp in sdata["key_points"])
            for cid in sdata.get("citations") or ():
                if str(cid) not in cited_ids:
                    cited_ids.append(str(cid))

    return BenchmarkRunArtifact(
        run_id=state.run_id,
        task_id=task.task_id,
        split="dev",
        workflow=task.workflow,
        query=task.query,
        terminal_outcome=terminal_outcome,
        terminal_reason=str(terminal_reason) if terminal_reason is not None else None,
        answer_text=answer_text,
        summary_text=summary_text,
        key_points=key_points,
        calculated_amount=calculated_amount,
        draft_final_amount=draft_final_amount,
        extracted_parameters=extracted_parameters,
        cited_ids=tuple(cited_ids),
        verified_evidence_hashes=verified_hashes,
        executed_tools=tuple(executed_tools),
        malformed_output=malformed_output,
        infra_error=infra_error,
        strategy=strategy_variant,
        regime=regime,
        model_tier=str(summary.get("model_tier")) if summary.get("model_tier") else None,
        latency_ms=float(summary["total_wall_ms"]),
        routing_wall_ms=float(summary["total_routing_wall_ms"]),
        prompt_tokens=int(summary["total_prompt_eval_tokens"]),
        eval_tokens=int(summary["total_eval_tokens"]),
        total_attempts=int(summary["total_attempts"]),
        total_escalations=int(summary["total_escalations"]),
        cold_load_count=int(summary["cold_load_count"]),
        eviction_count=int(summary["eviction_count"]),
    )


class BenchmarkTaskAdapter:
    """Dev-only common runner guaranteeing matched inputs and zero label leakage across A-F."""

    def __init__(
        self,
        *,
        dataset_root: Path,
        calibration_path: Path | None = None,
        top_k: int = BENCHMARK_TOP_K,
        split: Literal["dev", "held_out"] = "dev",
        allow_within_ctx_prompt_fallback: bool = False,
    ) -> None:
        if split != "dev":
            raise PermissionError(
                "Stage 6B BenchmarkTaskAdapter refuses non-dev split prior to bench-v1."
            )
        self._dataset_root = dataset_root
        self._top_k = top_k
        tasks, docs = load_runtime_inputs("dev", root=dataset_root)
        self._tasks: list[RuntimeTask] = tasks
        self._tasks_by_id: dict[str, RuntimeTask] = {t.task_id: t for t in tasks}
        self._docs: list[CorpusDocument] = docs
        self._cost_model: AdaptiveCostModel | None = None
        if calibration_path is not None:
            calibrations = load_quality_calibrations(calibration_path)
            self._cost_model = AdaptiveCostModel(
                quality=calibrations,
                timings=stage0_p1_timings(),
                policy=CostPolicy(
                    recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
                    beta_penalty_z=0.0,
                    allow_within_ctx_prompt_fallback=allow_within_ctx_prompt_fallback,
                ),
            )

    @property
    def tasks(self) -> tuple[RuntimeTask, ...]:
        return tuple(self._tasks)

    def task_doc_ids_map(self) -> dict[str, list[str]]:
        return {t.task_id: list(t.document_ids) for t in self._tasks}

    def run_task(
        self,
        *,
        task_id: str,
        strategy_variant: StrategyVariant,
        config: SwitchboardConfig,
        llm_executor: InferenceExecutor,
        regime_label: str,
        run_tag: str,
        num_predict: int = 192,
        max_total_latency_ms: float = 120_000.0,
    ) -> tuple[BenchmarkRunArtifact, dict[str, Any]]:
        """Execute a single dev task under identical query/corpus scoping without leakage."""
        task = self._tasks_by_id[task_id]
        visible = router_visible_request(task)
        corpus = development_corpus(task, self._docs, root=self._dataset_root)
        retriever = DeterministicBM25Retriever(corpus)

        routing_strategy, router, max_escalations = build_strategy_router(
            strategy_variant, cost_model=self._cost_model
        )
        run_id = (
            f"s6b_{run_tag}_{regime_label}_{strategy_variant}_{task.task_id}_"
            + hashlib.sha256(f"{task.task_id}:{strategy_variant}:{run_tag}".encode()).hexdigest()[
                :8
            ]
        )[:64]

        runner = SwitchboardWorkflowRunner(
            workflow_kind=WorkflowKind(str(visible["workflow"])),
            config=config,
            llm_executor=llm_executor,
            retriever=retriever,
            top_k=self._top_k,
            num_predict=num_predict,
            router=router,
        )
        state = runner.run(
            run_id=run_id,
            query=str(visible["query"]),
            routing_strategy=routing_strategy,
            max_escalations=max_escalations,
            max_total_latency_ms=max_total_latency_ms,
        )
        summary = summarize_workflow_run(state, config=config, expected_amount=None)
        artifact = state_to_benchmark_artifact(
            state=state,
            summary=summary,
            task=task,
            strategy_variant=strategy_variant,
            regime=regime_label,
        )
        trace_record: dict[str, Any] = {
            "artifact": artifact.model_dump(mode="json"),
            "runtime_summary": summary,
            "task_visible": visible,
            "document_ids": list(task.document_ids),
            "corpus_hash": corpus.corpus_hash,
            "top_k": self._top_k,
        }
        return artifact, trace_record

    def run_dev_sweep(
        self,
        *,
        strategies: Sequence[StrategyVariant],
        task_ids: Sequence[str] | None,
        config: SwitchboardConfig,
        llm_executor: InferenceExecutor,
        regime_label: str,
        run_tag: str,
        jsonl_out: Path | None = None,
    ) -> tuple[list[BenchmarkRunArtifact], list[dict[str, Any]]]:
        """Run matched tasks across multiple strategies using identical inputs."""
        selected_ids = list(task_ids) if task_ids is not None else [t.task_id for t in self._tasks]
        artifacts: list[BenchmarkRunArtifact] = []
        traces: list[dict[str, Any]] = []
        if jsonl_out is not None:
            jsonl_out.parent.mkdir(parents=True, exist_ok=True)
            jsonl_out.write_text("", encoding="utf-8")

        for tid in selected_ids:
            for strat in strategies:
                artifact, trace = self.run_task(
                    task_id=tid,
                    strategy_variant=strat,
                    config=config,
                    llm_executor=llm_executor,
                    regime_label=regime_label,
                    run_tag=run_tag,
                )
                artifacts.append(artifact)
                traces.append(trace)
                if jsonl_out is not None:
                    with jsonl_out.open("a", encoding="utf-8", newline="\n") as fh:
                        fh.write(json.dumps(trace, ensure_ascii=True, sort_keys=True) + "\n")
        return artifacts, traces
