"""Minimal Stage 2 CLI for executing bounded W1 and W2 workflows."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, TextIO

from pydantic import ValidationError

from switchboard.config import (
    SwitchboardConfig,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import ModelTier, RoutingStrategyId
from switchboard.executors import OllamaExecutor, build_dev_corpus
from switchboard.executors.base import InferenceExecutor
from switchboard.executors.mock import MockExecutor, MockResponseSpec
from switchboard.executors.retrieval import DEFAULT_TOP_K, DeterministicBM25Retriever
from switchboard.planner import MAX_WORKFLOW_STEPS, WorkflowKind
from switchboard.router import (
    AdaptiveCostModel,
    AdaptiveRequestRouter,
    AdaptiveStepRouter,
    CostPolicy,
    QualityCalibration,
    RecoveryPolicyMode,
    load_quality_calibrations,
    stage0_p1_timings,
)
from switchboard.runtime.fault_injection import (
    FaultInjectingExecutor,
    FaultKind,
    FaultSpec,
    build_checkpoint_fault_hook,
)
from switchboard.runtime.pipeline import execute_workflow
from switchboard.storage import CheckpointError, SQLiteCheckpointStore

_MOCK_DEV_RESPONSES: dict[str, MockResponseSpec] = {
    "extract_thresholds": MockResponseSpec(
        output_text=json.dumps(
            {
                "citations": ["w1_attendance_policy_v1#w1_att_p1"],
                "extracted_parameters": {
                    "base_fee_usd": "25.00",
                    "per_lab_fee_usd": "15.00",
                    "cap_usd": "100.00",
                    "missed_labs": "2",
                },
            }
        )
    ),
    "draft_letter": MockResponseSpec(
        output_text=json.dumps(
            {
                "citations": ["w1_attendance_policy_v1#w1_att_p1"],
                "final_amount": "55.00",
                "letter_text": (
                    "Under policy, the approved medical condonation fee for 2 missed "
                    "laboratories is 55.00 USD (25.00 USD base plus 15.00 USD per module, "
                    "capped at 100.00 USD)."
                ),
            }
        )
    ),
    "answer_with_citations": MockResponseSpec(
        output_text=json.dumps(
            {
                "citations": ["w2_library_guide_v1#w2_lib_p0"],
                "answer": (
                    "Undergraduate students may borrow up to 6 general circulation volumes for "
                    "14 calendar days with up to 2 online renewals."
                ),
                "claimed_numbers": ["6", "14", "2"],
            }
        )
    ),
    "structured_summary": MockResponseSpec(
        output_text=json.dumps(
            {
                "citations": ["w2_library_guide_v1#w2_lib_p0"],
                "summary": (
                    "Undergraduate students may borrow up to 6 general circulation volumes for "
                    "14 calendar days."
                ),
                "key_points": [
                    "6 general circulation volumes.",
                    "14 calendar days with 2 online renewals.",
                ],
            }
        )
    ),
}


_MAX_CALIBRATION_BYTES = 2 * 1024 * 1024


def _validate_cli_file_path(
    raw_path: str,
    *,
    flag: str,
    must_exist: bool = False,
    max_bytes: int | None = None,
) -> Path:
    if "\x00" in raw_path or not raw_path.strip():
        raise ValueError(f"{flag} must be a valid non-empty file path.")
    path = Path(raw_path)
    if path.exists() and path.is_dir():
        raise ValueError(f"{flag} cannot point to a directory: {raw_path!r}")
    if must_exist:
        if not path.is_file():
            raise ValueError(f"{flag} file does not exist: {raw_path!r}")
        if max_bytes is not None and path.stat().st_size > max_bytes:
            raise ValueError(f"{flag} exceeds maximum allowed size ({max_bytes} bytes).")
    return path


def build_parser() -> argparse.ArgumentParser:
    """Construct the minimal argument parser for Switchboard W1/W2 execution."""
    parser = argparse.ArgumentParser(
        prog="switchboard",
        description="Run bounded deterministic Switchboard v3 W1 or W2 workflows.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run_cmd = sub.add_parser("run", help="Execute a W1 or W2 workflow run.")
    run_cmd.add_argument("--workflow", required=True, choices=["W1", "W2"])
    run_cmd.add_argument("--query", required=True, help="Input query text.")
    run_cmd.add_argument("--tier", default=None, choices=["small", "large"])
    run_cmd.add_argument(
        "--strategy",
        default=None,
        choices=["A", "B", "C", "D", "E", "F"],
        help=(
            "Optional routing strategy (A=all-small, B=all-large, C=static, "
            "D=cascade, E=adaptive step-level, F=adaptive request-level)."
        ),
    )
    run_cmd.add_argument("--regime", default="P1-A", choices=["P1-A", "P1-B"])
    run_cmd.add_argument("--run-id", default="cli-run-1")
    run_cmd.add_argument(
        "--format",
        dest="response_format",
        default="json",
        choices=["none", "json"],
        help="Ollama structured JSON format setting (default: json).",
    )
    run_cmd.add_argument(
        "--mock",
        action="store_true",
        help="Run deterministically offline using MockExecutor instead of live Ollama.",
    )
    run_cmd.add_argument("--expected-amount", default=None)
    run_cmd.add_argument("--max-steps", type=int, default=None)
    run_cmd.add_argument("--max-attempts", type=int, default=None)
    run_cmd.add_argument("--max-escalations", type=int, default=None)
    run_cmd.add_argument(
        "--max-latency-ms",
        type=float,
        default=None,
        help="Maximum cumulative workflow latency budget in milliseconds.",
    )
    run_cmd.add_argument(
        "--calibration-json",
        default=None,
        help="Optional JSON file containing QualityCalibration records for Strategies E/F.",
    )
    run_cmd.add_argument(
        "--recovery-policy",
        default=RecoveryPolicyMode.STRICT_WILSON_ABSTAIN.value,
        choices=[m.value for m in RecoveryPolicyMode],
        help=(
            "Statistical eligibility & uncertainty recovery policy for Strategies E/F "
            "(default: strict_wilson_abstain)."
        ),
    )
    run_cmd.add_argument(
        "--beta-penalty-z",
        type=float,
        default=1.0,
        help="Standard-error penalty multiplier z for Beta(1,1) recovery modes (default: 1.0).",
    )
    run_cmd.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Optional retrieval top-k override (e.g. 2 to match Stage 4D dev calibration scope).",
    )
    run_cmd.add_argument(
        "--checkpoint-db",
        default=None,
        help="Optional SQLite WAL database path for durable atomic workflow checkpointing.",
    )
    run_cmd.add_argument(
        "--resume",
        action="store_true",
        help="Resume a workflow checkpoint from --checkpoint-db without repeating completed steps.",
    )
    run_cmd.add_argument(
        "--fault-inject",
        default=FaultKind.NONE.value,
        choices=[fk.value for fk in FaultKind],
        help="Opt-in deterministic fault injection mode (default: none).",
    )
    run_cmd.add_argument(
        "--fault-step",
        default=None,
        help="Target step_id for opt-in fault injection.",
    )
    run_cmd.add_argument(
        "--fault-attempt",
        type=int,
        default=1,
        help="Target attempt number (1..3) for opt-in fault injection (default: 1).",
    )
    run_cmd.add_argument(
        "--emit-checkpoint-events",
        action="store_true",
        help="Emit stderr checkpoint commit markers for external subprocess testing.",
    )
    run_cmd.add_argument("--deny-policy", action="store_true")
    run_cmd.add_argument("--refusal-reason", default=None)
    run_cmd.add_argument("--output-json", default=None, help="Optional file path to write JSON.")
    return parser


def _build_config(regime: str) -> SwitchboardConfig:
    if regime == "P1-B":
        return build_p1b_simultaneous_residency_config()
    return build_p1a_single_residency_config()


def main(
    argv: Sequence[str] | None = None,
    *,
    executor_override: InferenceExecutor | None = None,
    stdout: TextIO | None = None,
) -> int:
    """CLI entrypoint for Switchboard Stage 2 unified W1/W2 execution."""
    out = stdout or sys.stdout
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.strategy is not None and args.tier is not None:
        parser.error("--strategy and --tier are mutually exclusive; specify one.")
    if args.calibration_json is not None and args.strategy not in ("E", "F"):
        parser.error("--calibration-json is only valid with --strategy E or --strategy F.")
    recovery_mode = RecoveryPolicyMode(args.recovery_policy)
    if (
        recovery_mode != RecoveryPolicyMode.STRICT_WILSON_ABSTAIN or args.beta_penalty_z != 1.0
    ) and args.strategy not in ("E", "F"):
        parser.error("--recovery-policy and --beta-penalty-z require --strategy E or --strategy F.")
    if not 0.0 <= args.beta_penalty_z <= 3.0:
        parser.error("--beta-penalty-z must be in [0.0, 3.0].")

    config = _build_config(args.regime)
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    response_format: Literal["json"] | None = "json" if args.response_format == "json" else None
    routing_strategy = RoutingStrategyId(args.strategy) if args.strategy is not None else None
    fixed_tier = ModelTier(args.tier or "small") if routing_strategy is None else None
    router: AdaptiveStepRouter | AdaptiveRequestRouter | None = None
    if args.calibration_json is not None or args.strategy in ("E", "F"):
        calibrations: tuple[QualityCalibration, ...] = ()
        if args.calibration_json is not None:
            try:
                cal_path = _validate_cli_file_path(
                    args.calibration_json,
                    flag="--calibration-json",
                    must_exist=True,
                    max_bytes=_MAX_CALIBRATION_BYTES,
                )
                calibrations = load_quality_calibrations(cal_path)
            except (OSError, json.JSONDecodeError, ValueError, ValidationError) as exc:
                parser.error(f"Failed to load valid dev-only --calibration-json: {exc}")
        try:
            cost_policy = CostPolicy(
                recovery_mode=recovery_mode,
                beta_penalty_z=float(args.beta_penalty_z),
            )
        except ValidationError as exc:
            parser.error(f"Invalid --recovery-policy configuration: {exc}")
        cost_model = AdaptiveCostModel(
            timings=stage0_p1_timings(),
            quality=calibrations,
            policy=cost_policy,
        )
        if args.strategy == "E":
            router = AdaptiveStepRouter(
                cost_model=cost_model,
                max_escalations=(
                    MAX_WORKFLOW_STEPS if args.max_escalations is None else args.max_escalations
                ),
            )
        else:
            router = AdaptiveRequestRouter(cost_model=cost_model)

    owned_ollama: OllamaExecutor | None = None
    executor: InferenceExecutor
    if executor_override is not None:
        executor = executor_override
    elif args.mock:
        executor = MockExecutor(step_specs=dict(_MOCK_DEV_RESPONSES))
    else:
        owned_ollama = OllamaExecutor(config=config)
        executor = owned_ollama

    if args.resume and not args.checkpoint_db:
        parser.error("--resume requires --checkpoint-db.")
    fault_kind = FaultKind(args.fault_inject)
    if fault_kind == FaultKind.KILL_AFTER_COMMIT and not args.checkpoint_db:
        parser.error("--fault-inject kill_after_commit requires --checkpoint-db.")
    try:
        fault_spec = FaultSpec(
            fault_kind=fault_kind,
            target_step_id=args.fault_step,
            target_attempt_number=args.fault_attempt,
        )
    except ValidationError as exc:
        parser.error(f"Invalid fault injection configuration: {exc}")

    checkpoint_store: SQLiteCheckpointStore | None = None
    if args.checkpoint_db is not None:
        try:
            ckpt_path = _validate_cli_file_path(args.checkpoint_db, flag="--checkpoint-db")
            checkpoint_store = SQLiteCheckpointStore(ckpt_path)
        except (CheckpointError, OSError, ValueError) as exc:
            parser.error(f"Invalid --checkpoint-db: {exc}")

    wrapped_executor: InferenceExecutor = (
        FaultInjectingExecutor(executor, fault_spec)
        if fault_spec.fault_kind
        in (FaultKind.MALFORMED_JSON, FaultKind.MODEL_UNAVAILABLE, FaultKind.TIMEOUT)
        else executor
    )
    fault_hook = build_checkpoint_fault_hook(
        fault_spec,
        emit_stderr_events=bool(args.emit_checkpoint_events),
    )

    try:
        state, summary = execute_workflow(
            workflow_kind=WorkflowKind(args.workflow),
            run_id=args.run_id,
            query=args.query,
            config=config,
            llm_executor=wrapped_executor,
            retriever=retriever,
            fixed_model_tier=fixed_tier,
            routing_strategy=routing_strategy,
            router=router,
            policy_allowed=not args.deny_policy,
            refusal_reason=args.refusal_reason,
            max_total_steps=args.max_steps,
            max_total_attempts=args.max_attempts,
            max_escalations=args.max_escalations,
            max_total_latency_ms=args.max_latency_ms,
            top_k=DEFAULT_TOP_K if args.top_k is None else args.top_k,
            response_format=response_format,
            expected_amount=args.expected_amount,
            checkpoint_store=checkpoint_store,
            resume=bool(args.resume),
            on_checkpoint_saved=fault_hook,
        )
    except CheckpointError as exc:
        parser.error(f"Checkpoint recovery error: {exc}")
    finally:
        if checkpoint_store is not None:
            checkpoint_store.close()
        if owned_ollama is not None:
            owned_ollama.close()

    rendered = json.dumps(summary, indent=2, sort_keys=True)
    if args.output_json:
        try:
            out_path = _validate_cli_file_path(args.output_json, flag="--output-json")
        except (OSError, ValueError) as exc:
            parser.error(f"Invalid --output-json: {exc}")
        out_path.write_text(rendered + "\n", encoding="utf-8")
    out.write(rendered + "\n")
    return 0 if state.terminal_outcome is not None else 1


__all__ = ["build_parser", "main"]
