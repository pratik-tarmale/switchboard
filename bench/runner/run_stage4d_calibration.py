"""Stage 4D development-only calibration runner (exclusively split='dev' tasks)."""

from __future__ import annotations

import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.dev_calibration.dataset import DevCalibrationTask, build_dev_calibration_tasks  # noqa: E402
from bench.runner.run_stage3c_live_eval import _unload_approved_models  # noqa: E402

from switchboard.config import (  # noqa: E402
    HARDWARE_VALIDATED_MAX_CTX,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import ModelTier, RoutingStrategyId, TaskTerminalOutcome  # noqa: E402
from switchboard.executors import DeterministicBM25Retriever, OllamaExecutor  # noqa: E402
from switchboard.executors.calculator import parse_strict_decimal  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
)
from switchboard.planner import (  # noqa: E402
    StepInputPayload,
    StepKind,
    StepLifecycleState,
    WorkflowDefinition,
    WorkflowExecutionState,
    WorkflowKind,
    build_w1_workflow,
    build_w2_workflow,
)
from switchboard.resource_guard import (  # noqa: E402
    NvidiaSmiVramProvider,
    ResourceGuard,
    Win32HostRamProvider,
)
from switchboard.router import (  # noqa: E402
    ESCALATION_ELIGIBLE_CATEGORIES,
    DevCalibrationEpisode,
    StepComplexity,
    build_dev_calibration_artifact,
    schema_field_count_for_step,
)
from switchboard.runtime._tokens import estimate_tokens  # noqa: E402
from switchboard.runtime.pipeline import (  # noqa: E402
    SwitchboardWorkflowRunner,
    build_workflow_prompt_builder,
    summarize_workflow_run,
)
from switchboard.validators.workflow_validators import extract_normalized_decimals  # noqa: E402


def _extract_failure_category(msg: str | None) -> str | None:
    if msg and msg.startswith("[") and "]" in msg:
        tag = msg[1 : msg.index("]")].strip()
        return tag or None
    return None


def _episodes_from_run(
    task: DevCalibrationTask,
    state: WorkflowExecutionState,
    summary: dict[str, Any],
    *,
    workflow_def: WorkflowDefinition,
    cfg: Any,
) -> list[DevCalibrationEpisode]:
    """Convert one WorkflowExecutionState into independent DevCalibrationEpisode records."""
    episodes: list[DevCalibrationEpisode] = []
    outcome = state.terminal_outcome or TaskTerminalOutcome.FAILED
    pb = build_workflow_prompt_builder(task.workflow_kind)

    calc_match = True
    w2_answer_ok = True
    if task.workflow_kind == WorkflowKind.W1 and task.expected_amount is not None:
        calc_match = summary.get("calculated_amount") == task.expected_amount
    elif task.workflow_kind == WorkflowKind.W2:
        ans = str(summary.get("answer") or "")
        ans_nums = extract_normalized_decimals(ans)
        exp_nums = {parse_strict_decimal(n).normalize() for n in task.expected_numbers}
        w2_answer_ok = exp_nums.issubset(ans_nums)

    upstream_outputs: dict[str, dict[str, Any]] = {}
    for step_id in state.execution_order:
        rec = state.step_states[step_id]
        step_spec = workflow_def.step_by_id(step_id)
        if rec.final_output is not None:
            upstream_outputs[step_id] = {
                "step_kind": str(rec.step_kind),
                "data": dict(rec.final_output.data),
                "raw_text": rec.final_output.raw_text,
            }

        if rec.step_kind not in (
            StepKind.LLM_EXTRACT,
            StepKind.LLM_DRAFT,
            StepKind.LLM_QA,
            StepKind.LLM_SUMMARY,
        ):
            continue

        evidence_count = 2
        schema_fields = schema_field_count_for_step(rec.step_kind)
        complexity = StepComplexity.COMPLEX

        try:
            preview_req = pb(
                step_spec,
                StepInputPayload(
                    run_id=state.run_id,
                    workflow_kind=task.workflow_kind,
                    step_id=step_spec.step_id,
                    step_kind=step_spec.kind,
                    attempt_number=1,
                    query=task.query,
                    upstream_outputs={
                        dep: upstream_outputs[dep]
                        for dep in step_spec.depends_on
                        if dep in upstream_outputs
                    },
                ),
                cfg.small_model,
            )
            routing_prompt_est = min(
                HARDWARE_VALIDATED_MAX_CTX, estimate_tokens(preview_req.prompt)
            )
        except Exception:
            routing_prompt_est = 1024

        for idx, att in enumerate(rec.attempts):
            if att.error is not None:
                print(
                    f"  [INFRA_ABORT] {task.task_id}/{rec.step_id}: "
                    f"{att.error.kind.value}: {att.error.message}"
                )
                continue
            tier = (
                att.routing_decision.selected_tier
                if att.routing_decision is not None
                else ModelTier.SMALL
            )
            after_small = idx > 0 and att.attempt_number == 2
            prompt_tokens = routing_prompt_est
            if att.inference_result is not None:
                pe = att.inference_result.telemetry.prompt_eval_count
                if pe is not None and pe > 0:
                    prompt_tokens = min(HARDWARE_VALIDATED_MAX_CTX, max(routing_prompt_est, pe))

            validator_ok = bool(att.validator_passed)
            if validator_ok:
                if rec.step_kind == StepKind.LLM_EXTRACT and not calc_match:
                    succeeded = False
                    fcat: str | None = "arithmetic_mismatch"
                    elig_fail = True
                elif rec.step_kind == StepKind.LLM_QA and not w2_answer_ok:
                    succeeded = False
                    fcat = "factual_support_error"
                    elig_fail = True
                else:
                    succeeded = True
                    fcat = None
                    elig_fail = False
            else:
                succeeded = False
                fcat = _extract_failure_category(att.validator_message)
                elig_fail = att.final_state == StepLifecycleState.ESCALATION_PENDING or (
                    fcat in ESCALATION_ELIGIBLE_CATEGORIES if fcat else False
                )

            episodes.append(
                DevCalibrationEpisode(
                    task_id=task.task_id,
                    doc_family=task.calibration_family,
                    split="dev",
                    workflow_kind=task.workflow_kind,
                    step_id=rec.step_id,
                    step_kind=rec.step_kind,
                    complexity=complexity,
                    tier=tier,
                    after_small_failure=after_small,
                    prompt_tokens=prompt_tokens,
                    output_token_cap=192,
                    evidence_count=evidence_count,
                    schema_field_count=schema_fields,
                    succeeded=succeeded,
                    eligible_failure=elig_fail,
                    failure_category=fcat,
                    terminal_outcome=outcome,
                    measured_latency_ms=round(att.duration_ns / 1_000_000, 3),
                )
            )
    return episodes


def main() -> int:
    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    episodes_path = results_dir / f"stage4d_dev_calibration_episodes_{run_ts}.jsonl"
    artifact_path = results_dir / f"stage4d_dev_calibration_{run_ts}.json"

    cfg = build_p1b_simultaneous_residency_config()
    approved_tags = (cfg.small_model.tag, cfg.large_model.tag)
    guard = ResourceGuard.create_default()
    ram_before = Win32HostRamProvider().read_ram()
    vram_before = NvidiaSmiVramProvider().read_vram()
    admin = OllamaHttpTransport(OllamaTransportConfig(base_url=cfg.ollama_base_url))

    tasks = build_dev_calibration_tasks()
    all_episodes: list[DevCalibrationEpisode] = []
    t0 = time.perf_counter()

    try:
        tags_res = admin.get_tags()
        if not tags_res.ok or tags_res.data is None:
            raise RuntimeError("Preflight /api/tags failed")
        installed = {m.name: m.digest for m in tags_res.data.models}
        for m in (cfg.small_model, cfg.large_model):
            if installed.get(m.tag) != m.digest:
                raise RuntimeError(f"Digest mismatch for {m.tag}")

        _unload_approved_models(admin, approved_tags)
        executor = OllamaExecutor(config=cfg, resource_guard=guard)
        wf_defs = {
            WorkflowKind.W1: build_w1_workflow(),
            WorkflowKind.W2: build_w2_workflow(),
        }
        try:
            # Phase A: Strategy D across all 36 dev tasks gives SMALL unconditional attempts +
            # true conditional LARGE attempts following eligible SMALL validation failures.
            for idx, task in enumerate(tasks, start=1):
                retriever = DeterministicBM25Retriever(task.corpus)
                runner = SwitchboardWorkflowRunner(
                    workflow_kind=task.workflow_kind,
                    config=cfg,
                    llm_executor=executor,
                    retriever=retriever,
                    top_k=2,
                    response_format="json",
                )
                state = runner.run(
                    run_id=f"s4d-d-{idx:02d}-{run_ts}",
                    query=task.query,
                    routing_strategy=RoutingStrategyId.D,
                )
                summary = summarize_workflow_run(
                    state, config=cfg, expected_amount=task.expected_amount
                )
                eps = _episodes_from_run(
                    task, state, summary, workflow_def=wf_defs[task.workflow_kind], cfg=cfg
                )
                all_episodes.extend(eps)
                print(
                    f"[CAL-D {idx:02d}/{len(tasks)}] {task.task_id}: "
                    f"{summary['terminal_outcome']} eps={len(eps)} "
                    f"wall={summary['total_wall_ms']}ms"
                )

            # Unload approved models between Phase A and Phase B so LARGE has clean headroom.
            _unload_approved_models(admin, approved_tags)

            # Phase B: Strategy B (LARGE unconditional) across all 36 dev tasks gives independent
            # LARGE step outcomes (without selection-bias conditioning on SMALL failures).
            for idx, task in enumerate(tasks, start=1):
                retriever = DeterministicBM25Retriever(task.corpus)
                runner = SwitchboardWorkflowRunner(
                    workflow_kind=task.workflow_kind,
                    config=cfg,
                    llm_executor=executor,
                    retriever=retriever,
                    top_k=2,
                    response_format="json",
                )
                state = runner.run(
                    run_id=f"s4d-b-{idx:02d}-{run_ts}",
                    query=task.query,
                    routing_strategy=RoutingStrategyId.B,
                )
                summary = summarize_workflow_run(
                    state, config=cfg, expected_amount=task.expected_amount
                )
                eps = _episodes_from_run(
                    task, state, summary, workflow_def=wf_defs[task.workflow_kind], cfg=cfg
                )
                all_episodes.extend(eps)
                print(
                    f"[CAL-B {idx:02d}/{len(tasks)}] {task.task_id}: "
                    f"{summary['terminal_outcome']} eps={len(eps)} "
                    f"wall={summary['total_wall_ms']}ms"
                )
        finally:
            executor.close()
        cleanup = _unload_approved_models(admin, approved_tags)
    finally:
        admin.close()

    with episodes_path.open("w", encoding="utf-8") as fh:
        for ep in all_episodes:
            fh.write(ep.model_dump_json() + "\n")

    rel_ep = episodes_path.relative_to(_REPO_ROOT).as_posix()
    artifact = build_dev_calibration_artifact(
        all_episodes,
        corpus_id="dev_calibration_36_families_v1",
        corpus_hash=tasks[0].corpus.corpus_hash,
        created_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        source_episodes_path=rel_ep,
    )
    artifact_path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")

    elapsed_s = round(time.perf_counter() - t0, 2)
    print(
        f"CALIBRATION COMPLETE in {elapsed_s}s | episodes={len(all_episodes)} | "
        f"cells={len(artifact.uncertainty_summaries)} | cleanup={cleanup['after_resident']}"
    )
    print(f"RAM before/after avail={ram_before.avail_bytes} | VRAM={vram_before.free_mib}MiB")
    for cell in artifact.uncertainty_summaries:
        s = cell.success_estimate
        print(
            f"  cell=({cell.step_kind.value}, {cell.complexity.value}, {cell.tier.value}, "
            f"cond={cell.after_small_failure}) n={cell.task_count} k={cell.successes} "
            f"elig_fail={cell.eligible_failures} mean={s.mean:.3f} "
            f"ci=[{s.lower:.3f}, {s.upper:.3f}] pass_0.8={cell.meets_quality_threshold}"
        )
    print(f"WROTE {episodes_path}")
    print(f"WROTE {artifact_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
