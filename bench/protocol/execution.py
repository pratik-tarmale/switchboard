"""Label-blind execution adapter and isolated benchmark-only ablations."""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Literal

from bench.dataset.loader import load_runtime_inputs
from bench.dataset.schema import RuntimeTask
from bench.protocol.journal import Journal, append_event
from bench.protocol.manifest import ROOT, identity, require_reviewed_tag
from bench.runner.benchmark_adapter import build_strategy_router, state_to_benchmark_artifact
from bench.runner.run_stage3c_live_eval import _unload_approved_models

from switchboard.config import (
    SwitchboardConfig,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ModelTier,
    ResidencyObservation,
    RoutingStrategyId,
)
from switchboard.executors import DeterministicBM25Retriever, OllamaExecutor
from switchboard.executors.base import InferenceExecutor
from switchboard.executors.mock import MockExecutor, MockResponseSpec
from switchboard.executors.ollama_transport import OllamaHttpTransport, OllamaTransportConfig
from switchboard.executors.retrieval import CorpusDocument, FrozenCorpus
from switchboard.planner import WorkflowKind
from switchboard.resource_guard import NvidiaSmiVramProvider, ResourceGuard, Win32HostRamProvider
from switchboard.router import (
    AdaptiveCostModel,
    AdaptiveStepRouter,
    CostPolicy,
    RoutingBudget,
    RoutingContext,
    RoutingFeatures,
    load_quality_calibrations,
    stage0_p1_timings,
)
from switchboard.router.cost_model import LatencyBreakdown
from switchboard.router.strategies import AdaptiveRoutingEvaluation
from switchboard.runtime.pipeline import SwitchboardWorkflowRunner, summarize_workflow_run
from switchboard.storage.sqlite import SQLiteCheckpointStore, WorkflowCheckpoint


class BenchmarkCostModel(AdaptiveCostModel):
    def __init__(self, cfg: dict[str, Any], *, blind: bool, keep_alive_zero: bool) -> None:
        super().__init__(
            quality=load_quality_calibrations(ROOT / cfg["calibration_path"]),
            timings=stage0_p1_timings(),
            policy=CostPolicy.model_validate_json(json.dumps(cfg["routing_policy"])),
        )
        self.blind = blind
        self.keep_alive_zero = keep_alive_zero

    def _latency(self, f: RoutingFeatures, tier: ModelTier) -> LatencyBreakdown | None:
        if self.keep_alive_zero:
            f = f.model_copy(update={"resident_tiers": ()})
        value = super()._latency(f, tier)
        if value is not None and self.blind:
            value = value.model_copy(
                update={
                    "loading_ms": 0.0,
                    "switching_ms": 0.0,
                    "resource_check_ms": self.policy.resource_check_ms,
                }
            )
        return value


class NoPredictionBudgetRouter(AdaptiveStepRouter):
    """Only router budget estimates are ablated; actual runtime and hardware guards stay intact."""

    def evaluate_step(
        self, context: RoutingContext, config: SwitchboardConfig
    ) -> AdaptiveRoutingEvaluation:
        budget = RoutingBudget(
            remaining_attempts=42, remaining_escalations=6, remaining_latency_ms=3_600_000.0
        )
        return super().evaluate_step(context.model_copy(update={"budget": budget}), config)


class RecordingExecutor:
    def __init__(
        self,
        delegate: InferenceExecutor,
        path: Path,
        *,
        keep_alive: str | int,
        simulated: bool,
        expected_generation: dict[str, Any] | None = None,
    ) -> None:
        self.delegate, self.path = delegate, path
        self.keep_alive, self.simulated = keep_alive, simulated
        self.expected_generation = expected_generation

    def observe_residency(self, model: ModelIdentity) -> ResidencyObservation:
        return self.delegate.observe_residency(model)

    def execute(self, request: InferenceRequest) -> InferenceResult:
        request = request.model_copy(
            update={"config": request.config.model_copy(update={"keep_alive": self.keep_alive})}
        )
        actual = request.config.model_dump(mode="json")
        if self.expected_generation is not None and any(
            actual[k] != v for k, v in self.expected_generation.items()
        ):
            raise ValueError("Actual request differs from frozen generation configuration")
        append_event(
            self.path,
            {
                "event": "inference_started",
                "request": request.model_dump(mode="json"),
                "is_simulated": self.simulated,
            },
        )
        start = time.perf_counter_ns()
        result = self.delegate.execute(request)
        if self.simulated and self.keep_alive == 0 and isinstance(self.delegate, MockExecutor):
            self.delegate._resident.clear()
            result = result.model_copy(
                update={"residency_after": self.delegate.observe_residency(request.model)}
            )
        append_event(
            self.path,
            {
                "event": "inference_finished",
                "result": result.model_dump(mode="json"),
                "executor_observed_ns": time.perf_counter_ns() - start,
            },
        )
        return result


def resources(*, simulated: bool) -> dict[str, Any]:
    if simulated:
        return {"is_simulated": True, "ram": None, "vram": None}
    return {
        "is_simulated": False,
        "platform": platform.system(),
        "python": sys.version.split()[0],
        "gpu_identity": subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            text=True,
            timeout=5,
        ).strip(),
        "ram": Win32HostRamProvider().read_ram().model_dump(mode="json"),
        "vram": NvidiaSmiVramProvider().read_vram().model_dump(mode="json"),
    }


def inputs(
    split: Literal["dev", "held_out"],
) -> tuple[dict[str, RuntimeTask], list[CorpusDocument]]:
    if split not in ("dev", "held_out"):
        raise ValueError("Unknown split")
    if split == "held_out":
        require_reviewed_tag()
    tasks, documents = load_runtime_inputs(split, allow_held_out=split == "held_out")
    return {t.task_id: t for t in tasks}, documents


def execute_cell(
    cell: dict[str, Any],
    cfg: dict[str, Any],
    journal: Journal,
    tasks: dict[str, RuntimeTask],
    documents: list[CorpusDocument],
    *,
    simulated: bool,
) -> bool:
    if cell["split"] == "held_out":
        if simulated:
            raise PermissionError("Use development fixtures for simulation, never held-out inputs")
        require_reviewed_tag()
    if cell["config_sha256"] != identity(cfg):
        raise ValueError("Cell/configuration digest mismatch")
    if journal.completed(cell):
        return False
    variant = cfg["variants"][cell["variant"]]
    config = (
        build_p1a_single_residency_config()
        if cell["regime"] == "P1-A"
        else build_p1b_simultaneous_residency_config()
    )
    keep_alive = variant["keep_alive"]
    if keep_alive == 0:
        config = config.model_copy(update={"approved_keep_alives": ("5m", 0)})
    admin = None
    delegate: InferenceExecutor
    if simulated:
        delegate = MockExecutor(
            default_spec=MockResponseSpec(
                output_text=(
                    '{"abstain":true,"reason":"orchestration simulation; not a measurement"}'
                )
            ),
            single_model_residency=cell["regime"] == "P1-A",
        )
        setup: dict[str, Any] = {"after_resident": [], "is_simulated": True}
    else:
        admin = OllamaHttpTransport(OllamaTransportConfig(base_url=config.ollama_base_url))
        catalog, version = admin.get_tags(), admin.get_version()
        if not catalog.ok or catalog.data is None or not version.ok or version.data is None:
            admin.close()
            raise RuntimeError("Model catalog/server version unavailable; batch stays pending")
        if version.data.version != cfg["hardware"]["ollama_version"]:
            admin.close()
            raise RuntimeError("Frozen Ollama version changed; batch stays pending")
        found = {m.name: m.digest.removeprefix("sha256:") for m in catalog.data.models}
        if any(found.get(m.tag) != m.digest for m in (config.small_model, config.large_model)):
            admin.close()
            raise RuntimeError("Pinned model catalog mismatch; batch stays pending")
        append_event(
            journal.root / "batch_events.jsonl",
            {
                "event": "catalog_preflight",
                "catalog": catalog.data.model_dump(mode="json"),
                "server": version.data.model_dump(mode="json"),
            },
        )
        setup = _unload_approved_models(admin, (config.small_model.tag, config.large_model.tag))
        before = resources(simulated=False)
        if (
            before["gpu_identity"] != cfg["hardware"]["gpu_identity"]
            or before["platform"] != cfg["hardware"]["platform"]
            or before["python"] != cfg["hardware"]["python"]
            or setup["after_resident"]
        ):
            admin.close()
            raise RuntimeError("Hardware/software or initial residency mismatch; no cell started")
        # Uniform cold LARGE-capable envelope, before claiming ANY strategy cell.
        if (
            before["ram"]["avail_bytes"] is None
            or before["vram"]["free_mib"] is None
            or before["ram"]["avail_bytes"] < cfg["preflight"]["minimum_ram_bytes"]
            or before["vram"]["free_mib"] < cfg["preflight"]["minimum_vram_mib"]
        ):
            append_event(
                journal.root / "batch_events.jsonl",
                {"event": "preflight_pause", "cell": cell, "resources": before},
            )
            admin.close()
            raise RuntimeError("Preflight resource pressure: unstarted cells stay pending")
        delegate = OllamaExecutor(config=config, resource_guard=ResourceGuard.create_default())
    try:
        if not journal.begin(cell, is_simulated=simulated):
            return False
        path = journal.event_path(cell["run_id"])
        append_event(
            path,
            {
                "event": "preflight",
                "resources": resources(simulated=simulated),
                "setup": setup,
                "config": config.model_dump(mode="json"),
            },
        )
        task = tasks[cell["task_id"]]
        by_id = {d.doc_id: d for d in documents}
        corpus = FrozenCorpus(
            corpus_id="bv1_" + identity(task.task_id)[:32],
            corpus_kind="benchmark_frozen",
            documents=tuple(by_id[d] for d in task.document_ids),
        )
        cost = BenchmarkCostModel(
            cfg, blind=variant["residency_blind"], keep_alive_zero=keep_alive == 0
        )
        strategy, router, ceiling = build_strategy_router(variant["strategy"], cost_model=cost)
        if variant["no_prediction_budget"]:
            router = NoPredictionBudgetRouter(cost_model=cost)
        ceiling = (
            2
            if strategy in (RoutingStrategyId.D, RoutingStrategyId.E) and ceiling is None
            else (ceiling if ceiling is not None else 0)
        )
        executor = RecordingExecutor(
            delegate,
            path,
            keep_alive=keep_alive,
            simulated=simulated,
            expected_generation=cfg["generation"],
        )
        runner = SwitchboardWorkflowRunner(
            workflow_kind=WorkflowKind(task.workflow),
            config=config,
            llm_executor=executor,
            retriever=DeterministicBM25Retriever(corpus),
            top_k=cfg["retrieval"]["top_k"],
            num_predict=cfg["generation"]["num_predict"],
            router=router,
        )
        checkpoint = SQLiteCheckpointStore(
            journal.root / "checkpoints" / (cell["run_id"] + ".sqlite")
        )

        def saved(value: WorkflowCheckpoint) -> None:
            append_event(
                path, {"event": "checkpoint_committed", "checkpoint": value.model_dump(mode="json")}
            )

        started = time.perf_counter_ns()
        state = runner.run(
            run_id=cell["run_id"],
            query=task.query,
            routing_strategy=strategy,
            max_escalations=ceiling,
            max_total_latency_ms=cfg["execution"]["max_total_latency_ms"],
            checkpoint_store=checkpoint,
            on_checkpoint_saved=saved,
        )
        wall = (time.perf_counter_ns() - started) / 1_000_000
        summary = summarize_workflow_run(state, config=config, expected_amount=None)
        artifact = state_to_benchmark_artifact(
            state=state,
            summary=summary,
            task=task,
            strategy_variant=cell["variant"],
            regime=cell["regime"],
        )
        # The legacy converter is dev-only. Explicitly attach the authorized split here.
        artifact = artifact.model_copy(update={"split": cell["split"], "latency_ms": wall})
        journal.finish(
            cell,
            {
                "status": "COMPLETE",
                "is_simulated": simulated,
                "artifact": artifact.model_dump(mode="json"),
                "runtime_summary": summary,
                "workflow_state": state.model_dump(mode="json"),
                "corpus_hash": corpus.corpus_hash,
                "measured_latency_ms": wall,
                "runtime_only_latency_ms": summary["total_wall_ms"],
                "resources_after": resources(simulated=simulated),
                "setup": setup,
            },
        )
        return True
    except BaseException as exc:
        append_event(
            journal.event_path(cell["run_id"]),
            {
                "event": "controller_exception",
                "exception_type": type(exc).__name__,
                "detail": str(exc),
            },
        )
        raise
    finally:
        if isinstance(delegate, OllamaExecutor):
            delegate.close()
        if admin is not None:
            cleanup = _unload_approved_models(
                admin, (config.small_model.tag, config.large_model.tag)
            )
            append_event(
                journal.root / "batch_events.jsonl",
                {"event": "cell_cleanup", "run_id": cell["run_id"], "cleanup": cleanup},
            )
            admin.close()
