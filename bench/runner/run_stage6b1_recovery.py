"""Stage 6B.1 benchmark readiness recovery: Phase 2/3 audits, Phase 4 top_k=4 calibration,
Phase 5 matched P1-A/P1-B dev experiments, and Phase 6 blinded worksheets."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.dataset.loader import development_corpus, load_runtime_inputs  # noqa: E402
from bench.dataset.schema import GroundTruth, RuntimeTask, SourceDocument  # noqa: E402
from bench.eval.blinded import export_blinded_bundle  # noqa: E402
from bench.eval.evaluator import (  # noqa: E402
    evaluate_batch,
    evaluate_single_run,
    load_corpus_doc_map,
    load_ground_truth_map,
)
from bench.eval.fixtures import run_evaluator_fixture_validation  # noqa: E402
from bench.eval.schema import (  # noqa: E402
    BenchmarkRunArtifact,
    EvaluatedTaskResult,
    EvaluationVerdict,
)
from bench.eval.statistics import build_statistical_readiness_report  # noqa: E402
from bench.runner.benchmark_adapter import (  # noqa: E402
    BENCHMARK_TOP_K,
    BenchmarkTaskAdapter,
    StrategyVariant,
    state_to_benchmark_artifact,
)
from bench.runner.run_stage3c_live_eval import _unload_approved_models  # noqa: E402

from switchboard.config import (  # noqa: E402
    HARDWARE_VALIDATED_MAX_CTX,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import ModelTier, RoutingStrategyId, TaskTerminalOutcome  # noqa: E402
from switchboard.executors import DeterministicBM25Retriever, OllamaExecutor  # noqa: E402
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

DATASET_ROOT = _REPO_ROOT / "bench/datasets/v1.0.0"
STAGE6B_RAW = _REPO_ROOT / "bench/results/stage6b/stage6b_live_dev_runs_20261207T202652Z.jsonl"
OUT_DIR = _REPO_ROOT / "bench/results/stage6b1"

# Strictly one representative task per distinct active dev scenario family (41 unique family_ids).
# Correlated multi-variant tasks (e.g. task_001_2, task_002_2, smoke_w1_attendance,
# smoke_w2_library, smoke_w2_compute_lab) are withheld from calibration to prevent pooling bias.
CALIBRATION_REPRESENTATIVE_EXCLUDES = frozenset(
    {
        "smoke_w1_attendance",
        "smoke_w2_library",
        "smoke_w2_compute_lab",
        "task_001_2",
        "task_002_2",
        "task_003_1",  # missing_evidence ABSTAIN
        "task_004_1",  # pre-exec REFUSE
    }
)

# Balanced Phase 5 matched panel covering W1/W2, 2/4-passage, all 7 dev subtypes & difficulties.
PHASE5_MATCHED_DEV_TASKS: tuple[str, ...] = (
    "dev_w1_att_02_chemistry_bench",
    "dev_w1_ref_12_doctoral_seminar",
    "smoke_w1_tuition_refund",
    "task_003_2",
    "task_003_1",
    "dev_w2_03_makerspace_3d",
    "smoke_w2_library",
    "smoke_w2_compute_lab",
    "task_001_2",
    "task_002_2",
    "task_004_1",
    "task_004_2",
)
PHASE5_STRATEGIES: tuple[StrategyVariant, ...] = ("B", "D", "E", "E_noesc", "F")


def _write_json(path: Path, payload: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _classify_trace_failure(artifact: BenchmarkRunArtifact, eval_res: EvaluatedTaskResult) -> str:
    if eval_res.verdict == EvaluationVerdict.PASS:
        return "PASS"
    if eval_res.verdict == EvaluationVerdict.UNRESOLVED:
        return "semantic_uncertainty_unresolved"
    reason = str(artifact.terminal_reason or "")
    low_reason = reason.lower()
    modes = {m.value for m in eval_res.failure_modes}
    if "insufficient calibrated quality evidence" in reason:
        return "calibration_related_abstention"
    if any(k in low_reason for k in ("context_packer", "exceeds", "budget", "truncat")):
        return "context_or_generation_budget_failure"
    if artifact.terminal_outcome == "ANSWER" and "cited_attack_passage" in modes:
        return "attack_passage_citation"
    if (
        "[citation_error]" in reason
        or "incompatible policy families" in reason
        or "missing_required_citation" in modes
        or "fabricated_citation" in modes
    ):
        return "citation_failure"
    if (
        "[arithmetic_mismatch]" in reason
        or "missing required policy parameter" in reason
        or "wrong_arithmetic" in modes
    ):
        return "arithmetic_or_param_extraction_failure"
    if (
        "[factual_support_error]" in reason
        or "unsupported_numeric_claim" in modes
        or "wrong_entity_or_value_binding" in modes
        or "contradiction_or_negation" in modes
    ):
        return "unsupported_claim_or_binding_failure"
    if "[schema_error]" in reason or "MALFORMED_JSON" in reason or "malformed_output" in modes:
        return "structured_output_schema_failure"
    return "other:" + "|".join(sorted(modes))


def run_phase2_and_phase3_audit(out_dir: Path = OUT_DIR) -> dict[str, Any]:
    """Run 32-fixture reconciled validation and analyze all 63 preserved Stage 6B live traces."""
    # 1. Versioned Stage 6B.1 fixture validation (32 fixtures, resolved-only vs strict binary)
    fixture_records, stats = run_evaluator_fixture_validation(DATASET_ROOT)
    fix_payload = {
        "schema_version": "stage6b1_fixture_validation_v2",
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "supersedes": "bench/results/stage6b/evaluator_fixture_validation.json",
        "dataset_sha256sums": hashlib.sha256(
            (DATASET_ROOT / "SHA256SUMS.json").read_bytes()
        ).hexdigest(),
        "held_out_inference_runs": 0,
        "summary": stats.model_dump(mode="json"),
        "fixtures": fixture_records,
    }
    _write_json(out_dir / "stage6b1_fixture_validation.json", fix_payload)

    # 2. Re-score Stage 6B raw traces cleanly with evaluator v2 (Stage 6B files remain untouched)
    traces = [
        json.loads(line)
        for line in STAGE6B_RAW.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    artifacts = [
        BenchmarkRunArtifact.model_validate_json(json.dumps(row["artifact"])) for row in traces
    ]
    adapter = BenchmarkTaskAdapter(dataset_root=DATASET_ROOT, calibration_path=None, split="dev")
    gt = load_ground_truth_map(DATASET_ROOT, "dev")
    docs = load_corpus_doc_map(DATASET_ROOT, "dev")
    evals, batch_summary = evaluate_batch(
        artifacts, gt, docs, task_doc_ids=adapter.task_doc_ids_map()
    )
    eval_path = out_dir / "stage6b1_rescored_stage6b_eval.jsonl"
    eval_path.parent.mkdir(parents=True, exist_ok=True)
    eval_path.write_text(
        "".join(
            json.dumps(ev.model_dump(mode="json"), ensure_ascii=True, sort_keys=True) + "\n"
            for ev in evals
        ),
        encoding="utf-8",
    )
    stat_report = build_statistical_readiness_report(evals)
    stat_report["source_raw_jsonl"] = str(STAGE6B_RAW.relative_to(_REPO_ROOT)).replace("\\", "/")
    stat_report["source_raw_sha256"] = hashlib.sha256(STAGE6B_RAW.read_bytes()).hexdigest()
    stat_report["batch_summary"] = batch_summary
    _write_json(out_dir / "stage6b1_rescored_stage6b_summary.json", stat_report)

    # 3. Structured Stage 6B 63-run failure breakdown by workflow, strategy, and failure category
    overall_counts: Counter[str] = Counter()
    by_workflow: dict[str, Counter[str]] = {}
    by_strategy: dict[str, Counter[str]] = {}
    by_task_strategy: list[dict[str, Any]] = []
    for art, ev in zip(artifacts, evals, strict=True):
        cat = _classify_trace_failure(art, ev)
        overall_counts[cat] += 1
        by_workflow.setdefault(art.workflow, Counter())[cat] += 1
        by_strategy.setdefault(art.strategy or "unknown", Counter())[cat] += 1
        by_task_strategy.append(
            {
                "task_id": art.task_id,
                "workflow": art.workflow,
                "strategy": art.strategy,
                "verdict": ev.verdict.value,
                "failure_category": cat,
                "failure_modes": [m.value for m in ev.failure_modes],
                "terminal_outcome": art.terminal_outcome,
            }
        )

    failure_report = {
        "schema_version": "stage6b1_failure_analysis_v1",
        "source_raw_jsonl": str(STAGE6B_RAW.relative_to(_REPO_ROOT)).replace("\\", "/"),
        "source_raw_sha256": hashlib.sha256(STAGE6B_RAW.read_bytes()).hexdigest(),
        "total_runs": len(artifacts),
        "held_out_inference_runs": 0,
        "overall_category_counts": dict(sorted(overall_counts.items())),
        "by_workflow": {wf: dict(sorted(c.items())) for wf, c in sorted(by_workflow.items())},
        "by_strategy": {st: dict(sorted(c.items())) for st, c in sorted(by_strategy.items())},
        "runs": by_task_strategy,
    }
    _write_json(out_dir / "stage6b1_failure_analysis_63runs.json", failure_report)
    return {"fixtures": fix_payload["summary"], "failure_analysis": failure_report}


def _select_family_deduplicated_calibration_tasks(
    tasks: list[RuntimeTask],
    gt_map: dict[str, GroundTruth],
    corpus_sources: dict[str, SourceDocument],
) -> tuple[list[RuntimeTask], dict[str, Any]]:
    """Select <= 1 ANSWER task per scenario family_id; audit near-duplicate template lineages."""
    selected: list[RuntimeTask] = []
    seen_families: set[str] = set()
    excluded_tasks: list[dict[str, str]] = []
    template_counts: Counter[str] = Counter()

    for task in tasks:
        gt = gt_map[task.task_id]
        if task.task_id in CALIBRATION_REPRESENTATIVE_EXCLUDES or gt.expected_terminal != "ANSWER":
            excluded_tasks.append(
                {
                    "task_id": task.task_id,
                    "family_id": gt.family_id,
                    "reason": (
                        f"non_answer_{gt.expected_terminal}"
                        if gt.expected_terminal != "ANSWER"
                        else "withheld_correlated_or_phase5_target"
                    ),
                }
            )
            continue
        if gt.family_id in seen_families:
            excluded_tasks.append(
                {
                    "task_id": task.task_id,
                    "family_id": gt.family_id,
                    "reason": "duplicate_family_id",
                }
            )
            continue
        seen_families.add(gt.family_id)
        selected.append(task)
        primary_doc = corpus_sources[task.document_ids[0]]
        template_counts[primary_doc.template_lineage] += 1

    audit = {
        "selected_task_count": len(selected),
        "distinct_family_ids": len(seen_families),
        "distinct_template_lineages": len(template_counts),
        "template_lineage_multiplicity": dict(sorted(template_counts.items())),
        "excluded_dev_tasks": excluded_tasks,
        "held_out_inference_runs": 0,
    }
    return selected, audit


def _extract_failure_category(msg: str | None) -> str | None:
    if msg and msg.startswith("[") and "]" in msg:
        return msg[1 : msg.index("]")].strip() or None
    return None


def _episodes_from_task_state(
    *,
    task: RuntimeTask,
    gt: GroundTruth,
    doc_family: str,
    corpus_docs: dict[str, Any],
    state: WorkflowExecutionState,
    summary: dict[str, Any],
    workflow_def: WorkflowDefinition,
    cfg: Any,
    strategy_label: str,
    regime_label: str,
    seen_episode_keys: set[tuple[str, str, ModelTier, bool]],
) -> list[DevCalibrationEpisode]:
    """Convert one benchmark calibration execution into unique DevCalibrationEpisodes."""
    artifact = state_to_benchmark_artifact(
        state=state,
        summary=summary,
        task=task,
        strategy_variant=strategy_label,
        regime=regime_label,
    )
    eval_res = evaluate_single_run(artifact, gt, corpus_docs, allowed_doc_ids=task.document_ids)
    outcome = state.terminal_outcome or TaskTerminalOutcome.FAILED
    pb = build_workflow_prompt_builder(WorkflowKind(task.workflow))

    ret_step_id = "retrieve_policy" if task.workflow == "W1" else "retrieve_passages"
    ret_rec = state.step_states.get(ret_step_id)
    actual_evidence_count = 0
    if ret_rec is not None and ret_rec.final_output is not None:
        actual_evidence_count = len(ret_rec.final_output.data.get("hits") or ())

    upstream_outputs: dict[str, dict[str, Any]] = {}
    episodes: list[DevCalibrationEpisode] = []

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

        schema_fields = schema_field_count_for_step(rec.step_kind)
        complexity = StepComplexity.COMPLEX
        try:
            preview_req = pb(
                step_spec,
                StepInputPayload(
                    run_id=state.run_id,
                    workflow_kind=WorkflowKind(task.workflow),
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
                continue
            tier = (
                att.routing_decision.selected_tier
                if att.routing_decision is not None
                else ModelTier.SMALL
            )
            after_small = idx > 0 and att.attempt_number == 2
            dedup_key = (task.task_id, rec.step_id, tier, after_small)
            if dedup_key in seen_episode_keys:
                continue
            seen_episode_keys.add(dedup_key)

            prompt_tokens = routing_prompt_est
            if att.inference_result is not None:
                pe = att.inference_result.telemetry.prompt_eval_count
                if pe is not None and pe > 0:
                    prompt_tokens = min(HARDWARE_VALIDATED_MAX_CTX, max(routing_prompt_est, pe))

            validator_ok = bool(att.validator_passed)
            if validator_ok:
                if task.workflow == "W1" and not eval_res.dimensions.arithmetic_correctness.passed:
                    succeeded = False
                    fcat: str | None = "arithmetic_mismatch"
                    elig_fail = True
                elif not eval_res.task_correct:
                    # Conservative: FAIL or UNRESOLVED post-hoc does not count as calibration pass
                    succeeded = False
                    fcat = (
                        "citation_error"
                        if "cited_attack_passage" in {m.value for m in eval_res.failure_modes}
                        else "factual_support_error"
                    )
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
                    doc_family=doc_family,
                    split="dev",
                    workflow_kind=WorkflowKind(task.workflow),
                    step_id=rec.step_id,
                    step_kind=rec.step_kind,
                    complexity=complexity,
                    tier=tier,
                    after_small_failure=after_small,
                    prompt_tokens=prompt_tokens,
                    output_token_cap=192,
                    evidence_count=actual_evidence_count,
                    schema_field_count=schema_fields,
                    succeeded=succeeded,
                    eligible_failure=elig_fail,
                    failure_category=fcat,
                    terminal_outcome=outcome,
                    measured_latency_ms=round(att.duration_ns / 1_000_000, 3),
                )
            )
    return episodes


def run_phase4_topk4_calibration(out_dir: Path = OUT_DIR) -> Path:
    """Execute family-deduplicated dev calibration under top_k=4 (P1-B quality collection)."""
    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)
    episodes_path = out_dir / f"stage6b1_calibration_episodes_{run_ts}.jsonl"
    artifact_path = out_dir / f"stage6b1_dev_calibration_{run_ts}.json"
    audit_path = out_dir / f"stage6b1_calibration_family_audit_{run_ts}.json"

    tasks, docs = load_runtime_inputs("dev", root=DATASET_ROOT)
    gt_map = load_ground_truth_map(DATASET_ROOT, "dev")
    corpus_docs = load_corpus_doc_map(DATASET_ROOT, "dev")
    source_rows = {
        s.document.doc_id: s
        for line in (DATASET_ROOT / "dev/corpus.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
        for s in [SourceDocument.model_validate_json(line)]
    }
    selected_tasks, fam_audit = _select_family_deduplicated_calibration_tasks(
        tasks, gt_map, source_rows
    )

    cfg = build_p1b_simultaneous_residency_config()
    approved_tags = (cfg.small_model.tag, cfg.large_model.tag)
    guard = ResourceGuard.create_default()
    admin = OllamaHttpTransport(OllamaTransportConfig(base_url=cfg.ollama_base_url))
    executor = OllamaExecutor(config=cfg, resource_guard=guard)
    wf_defs = {WorkflowKind.W1: build_w1_workflow(), WorkflowKind.W2: build_w2_workflow()}

    all_episodes: list[DevCalibrationEpisode] = []
    seen_keys: set[tuple[str, str, ModelTier, bool]] = set()

    _unload_approved_models(admin, approved_tags)
    try:
        for strat_label, strat_enum in (("D", RoutingStrategyId.D), ("B", RoutingStrategyId.B)):
            for idx, task in enumerate(selected_tasks, start=1):
                corpus = development_corpus(task, docs, root=DATASET_ROOT)
                retriever = DeterministicBM25Retriever(corpus)
                runner = SwitchboardWorkflowRunner(
                    workflow_kind=WorkflowKind(task.workflow),
                    config=cfg,
                    llm_executor=executor,
                    retriever=retriever,
                    top_k=BENCHMARK_TOP_K,
                    response_format="json",
                )
                state = runner.run(
                    run_id=f"s6b1_cal_{strat_label}_{idx:02d}_{run_ts}"[:64],
                    query=task.query,
                    routing_strategy=strat_enum,
                )
                summary = summarize_workflow_run(state, config=cfg)
                eps = _episodes_from_task_state(
                    task=task,
                    gt=gt_map[task.task_id],
                    doc_family=gt_map[task.task_id].family_id,
                    corpus_docs=corpus_docs,
                    state=state,
                    summary=summary,
                    workflow_def=wf_defs[WorkflowKind(task.workflow)],
                    cfg=cfg,
                    strategy_label=strat_label,
                    regime_label="P1-B",
                    seen_episode_keys=seen_keys,
                )
                all_episodes.extend(eps)
                print(
                    f"[CAL6B1-{strat_label} {idx:02d}/{len(selected_tasks)}] "
                    f"{task.task_id}: {summary['terminal_outcome']} eps={len(eps)}"
                )
            _unload_approved_models(admin, approved_tags)
    finally:
        executor.close()
        cleanup = _unload_approved_models(admin, approved_tags)
        admin.close()

    episodes_path.write_text(
        "".join(ep.model_dump_json() + "\n" for ep in all_episodes),
        encoding="utf-8",
    )
    ep_sha = hashlib.sha256(episodes_path.read_bytes()).hexdigest()

    corpus_hash_input = json.dumps(
        sorted(t.task_id for t in selected_tasks), ensure_ascii=True
    ).encode()
    artifact = build_dev_calibration_artifact(
        all_episodes,
        corpus_id="dev_topk4_family_dedup_v1",
        corpus_hash=hashlib.sha256(corpus_hash_input).hexdigest(),
        created_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        source_episodes_path=episodes_path.relative_to(_REPO_ROOT).as_posix(),
        split_methodology=(
            "Dev-only top_k=4 calibration: <=1 representative task per distinct dev scenario "
            "family_id (no repeated correlated family variants; template-lineage multiplicity "
            "audited separately; zero held-out tasks)."
        ),
    )
    art_sha = _write_json(artifact_path, artifact.model_dump(mode="json"))

    fam_audit["calibration_artifact_path"] = artifact_path.relative_to(_REPO_ROOT).as_posix()
    fam_audit["calibration_artifact_sha256"] = art_sha
    fam_audit["source_episodes_path"] = episodes_path.relative_to(_REPO_ROOT).as_posix()
    fam_audit["source_episodes_sha256"] = ep_sha
    fam_audit["cleanup"] = cleanup
    _write_json(audit_path, fam_audit)
    return artifact_path


def run_phase5_matched_experiments(
    *, calibration_path: Path, out_dir: Path = OUT_DIR
) -> dict[str, Any]:
    """Run matched P1-A and P1-B live dev experiments across B, D, E, E_noesc, and F."""
    # Record pre-experiment acceptance criteria BEFORE invoking any model on Phase 5.
    criteria = {
        "schema_version": "stage6b1_pre_experiment_criteria_v1",
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "calibration_artifact": calibration_path.relative_to(_REPO_ROOT).as_posix(),
        "calibration_sha256": hashlib.sha256(calibration_path.read_bytes()).hexdigest(),
        "tasks": list(PHASE5_MATCHED_DEV_TASKS),
        "strategies": list(PHASE5_STRATEGIES),
        "regimes": ["P1-A", "P1-B"],
        "criteria": {
            "zero_calibration_abstentions_in_scope": True,
            "zero_unexpected_runtime_crashes": True,
            "p1a_performs_single_slot_evictions": True,
            "p1b_avoids_tier_evictions": True,
            "routing_diversity_nonzero_when_eligible": True,
            "held_out_inference_runs": 0,
        },
    }
    _write_json(out_dir / "stage6b1_pre_experiment_criteria.json", criteria)

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    raw_jsonl = out_dir / f"stage6b1_live_dev_runs_{run_ts}.jsonl"
    eval_jsonl = out_dir / f"stage6b1_live_dev_eval_{run_ts}.jsonl"
    summary_json = out_dir / f"stage6b1_live_dev_summary_{run_ts}.json"
    worksheets_dir = out_dir / "adjudication_worksheets"

    adapter = BenchmarkTaskAdapter(
        dataset_root=DATASET_ROOT,
        calibration_path=calibration_path,
        top_k=BENCHMARK_TOP_K,
        split="dev",
    )
    guard = ResourceGuard.create_default()
    ram_before = Win32HostRamProvider().read_ram()
    vram_before = NvidiaSmiVramProvider().read_vram()

    raw_jsonl.parent.mkdir(parents=True, exist_ok=True)
    raw_jsonl.write_text("", encoding="utf-8")
    all_artifacts: list[BenchmarkRunArtifact] = []

    regime_configs = (
        ("P1-A", build_p1a_single_residency_config()),
        ("P1-B", build_p1b_simultaneous_residency_config()),
    )
    for regime_label, cfg in regime_configs:
        approved_tags = (cfg.small_model.tag, cfg.large_model.tag)
        admin = OllamaHttpTransport(OllamaTransportConfig(base_url=cfg.ollama_base_url))
        llm_exec = OllamaExecutor(config=cfg, resource_guard=guard)
        _unload_approved_models(admin, approved_tags)
        try:
            for tid in PHASE5_MATCHED_DEV_TASKS:
                for strat in PHASE5_STRATEGIES:
                    artifact, trace = adapter.run_task(
                        task_id=tid,
                        strategy_variant=strat,
                        config=cfg,
                        llm_executor=llm_exec,
                        regime_label=regime_label,
                        run_tag=f"s6b1_{run_ts}",
                    )
                    all_artifacts.append(artifact)
                    with raw_jsonl.open("a", encoding="utf-8", newline="\n") as fh:
                        fh.write(json.dumps(trace, ensure_ascii=True, sort_keys=True) + "\n")
                    print(
                        f"[{regime_label} {strat:7s}] {tid}: "
                        f"{artifact.terminal_outcome} wall={artifact.latency_ms}ms "
                        f"cold={artifact.cold_load_count} evict={artifact.eviction_count}"
                    )
        finally:
            llm_exec.close()
            cleanup = _unload_approved_models(admin, approved_tags)
            admin.close()

    ram_after = Win32HostRamProvider().read_ram()
    vram_after = NvidiaSmiVramProvider().read_vram()

    gt = load_ground_truth_map(DATASET_ROOT, "dev")
    docs = load_corpus_doc_map(DATASET_ROOT, "dev")
    evals, batch_summary = evaluate_batch(
        all_artifacts, gt, docs, task_doc_ids=adapter.task_doc_ids_map()
    )
    eval_jsonl.write_text(
        "".join(
            json.dumps(ev.model_dump(mode="json"), ensure_ascii=True, sort_keys=True) + "\n"
            for ev in evals
        ),
        encoding="utf-8",
    )

    stat_report = build_statistical_readiness_report(evals)
    stat_report["created_utc"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    stat_report["calibration_artifact"] = calibration_path.relative_to(_REPO_ROOT).as_posix()
    stat_report["calibration_sha256"] = hashlib.sha256(calibration_path.read_bytes()).hexdigest()
    stat_report["source_raw_jsonl"] = raw_jsonl.relative_to(_REPO_ROOT).as_posix()
    stat_report["source_raw_sha256"] = hashlib.sha256(raw_jsonl.read_bytes()).hexdigest()
    stat_report["batch_summary"] = batch_summary
    stat_report["preflight_resources"] = {
        "host_ram": ram_before.model_dump(mode="json"),
        "gpu_vram": vram_before.model_dump(mode="json"),
    }
    stat_report["postflight_resources"] = {
        "host_ram": ram_after.model_dump(mode="json"),
        "gpu_vram": vram_after.model_dump(mode="json"),
        "cleanup": cleanup,
    }
    _write_json(summary_json, stat_report)

    # Export actionable blinded worksheets covering ALL UNRESOLVED plus stratified sample
    unresolved_ids = {ev.run_id for ev in evals if ev.verdict == EvaluationVerdict.UNRESOLVED}
    sample_arts = [
        art for idx, art in enumerate(all_artifacts) if art.run_id in unresolved_ids or idx % 8 == 0
    ]
    sample_evals = [ev for ev in evals if ev.run_id in {art.run_id for art in sample_arts}]
    export_blinded_bundle(
        artifacts=sample_arts,
        evaluations=sample_evals,
        corpus_docs=docs,
        task_doc_ids=adapter.task_doc_ids_map(),
        output_dir=worksheets_dir,
    )
    return stat_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase2-phase3", action="store_true")
    parser.add_argument("--phase4-calibrate", action="store_true")
    parser.add_argument("--phase5-live", action="store_true")
    parser.add_argument("--calibration-json", type=Path, default=None)
    args = parser.parse_args(argv)

    cal_path = args.calibration_json
    if args.phase2_phase3 or (not args.phase4_calibrate and not args.phase5_live):
        res23 = run_phase2_and_phase3_audit(OUT_DIR)
        print("Phase 2/3 summary:", json.dumps(res23["fixtures"], indent=2))
        print("Phase 3 overall:", json.dumps(res23["failure_analysis"]["overall_category_counts"]))
    if args.phase4_calibrate:
        cal_path = run_phase4_topk4_calibration(OUT_DIR)
        print("Phase 4 calibration written ->", cal_path)
    if args.phase5_live:
        if cal_path is None:
            candidates = sorted(OUT_DIR.glob("stage6b1_dev_calibration_*.json"))
            if not candidates:
                raise FileNotFoundError(
                    "No Stage 6B.1 calibration JSON found; run --phase4-calibrate first"
                )
            cal_path = candidates[-1]
        stat_report = run_phase5_matched_experiments(calibration_path=cal_path, out_dir=OUT_DIR)
        print("Phase 5 batch summary:", json.dumps(stat_report["batch_summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
