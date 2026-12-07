"""Stage 5A deterministic offline tests for WAL-mode SQLite workflow checkpointing & recovery."""

from __future__ import annotations

import json
import sqlite3
from io import StringIO
from pathlib import Path
from typing import Any

import pytest

from switchboard.cli import _MOCK_DEV_RESPONSES
from switchboard.cli import main as cli_main
from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    InferenceRequest,
    InferenceResult,
    ModelTier,
    ResidencyObservation,
    RoutingStrategyId,
    TaskTerminalOutcome,
)
from switchboard.executors import DeterministicBM25Retriever, MockExecutor, build_dev_corpus
from switchboard.executors.mock import MockResponseSpec
from switchboard.executors.retrieval import RetrievalToolRunner
from switchboard.planner import (
    StepInputPayload,
    StepKind,
    StepLifecycleState,
    StepOutputPayload,
    WorkflowInput,
    WorkflowKind,
    WorkflowLifecycleState,
    build_w1_workflow,
    build_w2_workflow,
)
from switchboard.router import (
    AdaptiveCostModel,
    AdaptiveRequestRouter,
    AdaptiveStepRouter,
    CostPolicy,
    QualityCalibration,
    RecoveryPolicyMode,
    StepComplexity,
    stage0_p1_timings,
)
from switchboard.runtime import SequentialWorkflowRuntime, execute_workflow
from switchboard.runtime.pipeline import build_workflow_prompt_builder
from switchboard.runtime.w1_workflow import W1ToolRunner, derive_trusted_w1_calculation
from switchboard.storage import (
    CHECKPOINT_SCHEMA_VERSION,
    CheckpointCompatibilityError,
    CheckpointConcurrencyError,
    CheckpointCorruptionError,
    CheckpointIntegrityError,
    CheckpointMismatchError,
    CheckpointNotFoundError,
    CheckpointSecurityError,
    SQLiteCheckpointStore,
    WorkflowCheckpoint,
)
from switchboard.validators import ContextPacker, SwitchboardStepValidator


class _SimulatedCrash(BaseException):
    """Sentinel BaseException simulating abrupt OS kill (SIGKILL) bypassing except Exception."""


class _TrackingMockExecutor:
    """Wrap MockExecutor to count per-step LLM calls and residency re-observations."""

    def __init__(self, inner: MockExecutor, *, fail_calls_matching: dict[str, int] | None = None):
        self._inner = inner
        self.calls: list[tuple[str, str]] = []
        self.residency_probes: int = 0
        self._fail_calls_matching = fail_calls_matching or {}

    def observe_residency(self, model: Any) -> ResidencyObservation:
        self.residency_probes += 1
        return self._inner.observe_residency(model)

    def execute(self, request: InferenceRequest) -> InferenceResult:
        self.calls.append((request.step_id, request.model.tag))
        if self._fail_calls_matching.get(request.step_id) == len(
            [c for c in self.calls if c[0] == request.step_id]
        ):
            raise _SimulatedCrash(f"Simulated kill -9 before completing step '{request.step_id}'")
        return self._inner.execute(request)

    def close(self) -> None:
        self._inner.close()


class _TrackingW1Tools(W1ToolRunner):
    def __init__(self, retriever: DeterministicBM25Retriever, *, top_k: int = 2) -> None:
        super().__init__(RetrievalToolRunner(retriever, top_k=top_k))
        self.calls: list[str] = []

    def run_step(self, step: Any, step_input: StepInputPayload) -> StepOutputPayload:
        self.calls.append(step.step_id)
        return super().run_step(step, step_input)


def _valid_w1_specs() -> dict[str, MockResponseSpec]:
    return {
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
    }


def _w2_small_calibrations() -> tuple[QualityCalibration, ...]:
    src = "unit_test_dev_cal"
    return (
        QualityCalibration(
            step_kind=StepKind.LLM_QA,
            complexity=StepComplexity.COMPLEX,
            tier=ModelTier.SMALL,
            after_small_failure=False,
            task_count=24,
            successes=23,
            eligible_failures=1,
            max_prompt_tokens=2048,
            max_output_tokens=256,
            max_evidence_count=8,
            max_schema_fields=16,
            development_source=src,
        ),
        QualityCalibration(
            step_kind=StepKind.LLM_QA,
            complexity=StepComplexity.COMPLEX,
            tier=ModelTier.LARGE,
            after_small_failure=False,
            task_count=24,
            successes=23,
            eligible_failures=1,
            max_prompt_tokens=2048,
            max_output_tokens=256,
            max_evidence_count=8,
            max_schema_fields=16,
            development_source=src,
        ),
        QualityCalibration(
            step_kind=StepKind.LLM_SUMMARY,
            complexity=StepComplexity.COMPLEX,
            tier=ModelTier.SMALL,
            after_small_failure=False,
            task_count=24,
            successes=24,
            eligible_failures=0,
            max_prompt_tokens=2048,
            max_output_tokens=256,
            max_evidence_count=8,
            max_schema_fields=16,
            development_source=src,
        ),
        QualityCalibration(
            step_kind=StepKind.LLM_SUMMARY,
            complexity=StepComplexity.COMPLEX,
            tier=ModelTier.LARGE,
            after_small_failure=False,
            task_count=24,
            successes=23,
            eligible_failures=1,
            max_prompt_tokens=2048,
            max_output_tokens=256,
            max_evidence_count=8,
            max_schema_fields=16,
            development_source=src,
        ),
    )


def test_atomic_transaction_rollback_and_idempotent_writes(tmp_path: Path) -> None:
    db_path = tmp_path / "checkpoints.db"
    store = SQLiteCheckpointStore(db_path)
    cfg = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())

    # Capture real running and completed checkpoints via clean runtime callback.
    captured: list[WorkflowCheckpoint] = []
    state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="atomicity-run-1",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True),
        retriever=retriever,
        top_k=2,
        fixed_model_tier=ModelTier.LARGE,
        expected_amount="55.00",
        on_checkpoint_saved=captured.append,
        checkpoint_store=SQLiteCheckpointStore(tmp_path / "capture.db"),
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert len(captured) >= 3
    running_ckpt = captured[1]
    completed_ckpt = captured[-1]

    # Simulate crash mid-transaction during initial write -> full ROLLBACK leaves DB empty.
    def _boom() -> None:
        raise _SimulatedCrash("Injected disk error before COMMIT")

    with pytest.raises(_SimulatedCrash):
        store.save_checkpoint(running_ckpt, after_write_before_commit=_boom)
    assert not store.has_checkpoint("atomicity-run-1")

    # Commit running_ckpt cleanly, then verify duplicate identical write is idempotent (False).
    assert store.save_checkpoint(running_ckpt) is True
    assert store.save_checkpoint(running_ckpt) is False

    # Crash mid-transaction during COMPLETED update -> ROLLBACK preserves prior running_ckpt intact.
    with pytest.raises(_SimulatedCrash):
        store.save_checkpoint(completed_ckpt, after_write_before_commit=_boom)
    loaded = store.load_checkpoint("atomicity-run-1")
    assert loaded.digest_hex() == running_ckpt.digest_hex()
    assert loaded.state.lifecycle_state == WorkflowLifecycleState.RUNNING

    # Commit COMPLETED state cleanly; rejecting conflicting overwrite on terminal run.
    assert store.save_checkpoint(completed_ckpt) is True
    with pytest.raises(CheckpointIntegrityError):
        store.save_checkpoint(running_ckpt)


def test_crash_and_resume_skips_committed_steps_and_reobserves_residency(tmp_path: Path) -> None:
    db_path = tmp_path / "recovery.db"
    cfg = build_p1b_simultaneous_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    wf = build_w1_workflow()
    packer = ContextPacker()
    validator = SwitchboardStepValidator(
        context_packer=packer, trusted_calc_deriver=derive_trusted_w1_calculation
    )

    wf_input = WorkflowInput(
        run_id="crash-resume-w1",
        workflow_kind=WorkflowKind.W1,
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        routing_strategy=RoutingStrategyId.B,
        max_total_steps=5,
        max_total_attempts=5,
    )

    # Process 1 crashes mid-step on draft_letter after retrieve, extract, calculate commit.
    tools_p1 = _TrackingW1Tools(retriever, top_k=2)
    exec_p1 = _TrackingMockExecutor(
        MockExecutor(step_specs=_valid_w1_specs()),
        fail_calls_matching={"draft_letter": 1},
    )
    rt_p1 = SequentialWorkflowRuntime(
        config=cfg,
        llm_executor=exec_p1,
        tool_runner=tools_p1,
        validator=validator,
        prompt_builder=build_workflow_prompt_builder(WorkflowKind.W1, packer),
    )
    store_p1 = SQLiteCheckpointStore(db_path)
    with pytest.raises(_SimulatedCrash):
        rt_p1.run(wf, wf_input, checkpoint_store=store_p1, corpus_hash=retriever.corpus.corpus_hash)

    assert tools_p1.calls == ["retrieve_policy", "calculate_amount"]
    assert [s for s, _ in exec_p1.calls] == ["extract_thresholds", "draft_letter"]

    # Process 2 opens a brand-new SQLiteCheckpointStore & runtime and resumes cleanly.
    tools_p2 = _TrackingW1Tools(retriever, top_k=2)
    exec_p2 = _TrackingMockExecutor(MockExecutor(step_specs=_valid_w1_specs()))
    rt_p2 = SequentialWorkflowRuntime(
        config=cfg,
        llm_executor=exec_p2,
        tool_runner=tools_p2,
        validator=validator,
        prompt_builder=build_workflow_prompt_builder(WorkflowKind.W1, packer),
    )
    store_p2 = SQLiteCheckpointStore(db_path)
    resumed_state = rt_p2.run(
        wf,
        wf_input,
        checkpoint_store=store_p2,
        resume=True,
        corpus_hash=retriever.corpus.corpus_hash,
    )

    assert resumed_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    # Committed steps (retrieve_policy, extract_thresholds, calculate_amount) NEVER re-executed!
    assert tools_p2.calls == ["validate_letter"]
    assert [s for s, _ in exec_p2.calls] == ["draft_letter"]
    assert exec_p2.residency_probes >= 1  # Live residency re-observed upon recovery.

    # Calling resume again on an already-COMPLETED checkpoint executes ZERO steps or tools.
    tools_p3 = _TrackingW1Tools(retriever, top_k=2)
    exec_p3 = _TrackingMockExecutor(MockExecutor(step_specs=_valid_w1_specs()))
    rt_p3 = SequentialWorkflowRuntime(
        config=cfg,
        llm_executor=exec_p3,
        tool_runner=tools_p3,
        validator=validator,
        prompt_builder=build_workflow_prompt_builder(WorkflowKind.W1, packer),
    )
    replay_state = rt_p3.run(
        wf,
        wf_input,
        checkpoint_store=SQLiteCheckpointStore(db_path),
        resume=True,
        corpus_hash=retriever.corpus.corpus_hash,
    )
    assert replay_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert tools_p3.calls == []
    assert exec_p3.calls == []


def test_escalation_pending_recovery_preserves_retry_and_escalation_limits(tmp_path: Path) -> None:
    db_path = tmp_path / "esc_recovery.db"
    cfg = build_p1b_simultaneous_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    wf = build_w1_workflow()
    packer = ContextPacker()
    validator = SwitchboardStepValidator(
        context_packer=packer, trusted_calc_deriver=derive_trusted_w1_calculation
    )

    # Force SMALL extract_thresholds to fail JSON -> ESCALATION_PENDING, while LARGE succeeds.
    bad_small_specs = {
        **_valid_w1_specs(),
        "extract_thresholds": MockResponseSpec(output_text="{bad json"),
    }
    tier_specs = {
        ModelTier.SMALL: bad_small_specs,
        ModelTier.LARGE: _valid_w1_specs(),
    }

    class _TierAwareCrashExecutor:
        def __init__(self, *, crash_on_large_extract: bool) -> None:
            self.calls: list[tuple[str, ModelTier]] = []
            self._crash_on_large = crash_on_large_extract
            self._small = MockExecutor(step_specs=tier_specs[ModelTier.SMALL])
            self._large = MockExecutor(step_specs=tier_specs[ModelTier.LARGE])

        def observe_residency(self, model: Any) -> ResidencyObservation:
            return self._small.observe_residency(model)

        def execute(self, request: InferenceRequest) -> InferenceResult:
            self.calls.append((request.step_id, request.model.tier))
            if (
                self._crash_on_large
                and request.step_id == "extract_thresholds"
                and request.model.tier == ModelTier.LARGE
            ):
                raise _SimulatedCrash("Crash while Attempt 2 escalated LARGE is in flight")
            delegate = self._small if request.model.tier == ModelTier.SMALL else self._large
            return delegate.execute(request)

        def close(self) -> None:
            self._small.close()
            self._large.close()

    wf_input = WorkflowInput(
        run_id="esc-crash-1",
        workflow_kind=WorkflowKind.W1,
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        routing_strategy=RoutingStrategyId.D,
        max_total_steps=5,
        max_total_attempts=6,
        max_escalations=1,
    )

    ex1 = _TierAwareCrashExecutor(crash_on_large_extract=True)
    rt1 = SequentialWorkflowRuntime(
        config=cfg,
        llm_executor=ex1,
        tool_runner=W1ToolRunner(RetrievalToolRunner(retriever, top_k=2)),
        validator=validator,
        prompt_builder=build_workflow_prompt_builder(WorkflowKind.W1, packer),
    )
    with pytest.raises(_SimulatedCrash):
        rt1.run(
            wf,
            wf_input,
            checkpoint_store=SQLiteCheckpointStore(db_path),
            corpus_hash=retriever.corpus.corpus_hash,
        )
    assert ex1.calls == [
        ("extract_thresholds", ModelTier.SMALL),
        ("extract_thresholds", ModelTier.LARGE),
    ]

    mid_ckpt = SQLiteCheckpointStore(db_path).load_checkpoint("esc-crash-1")
    assert (
        mid_ckpt.state.step_states["extract_thresholds"].state
        == StepLifecycleState.ESCALATION_PENDING
    )
    assert mid_ckpt.state.total_escalations == 1

    # Resume executes ONLY Attempt 2 (LARGE) on extract_thresholds, NEVER repeating SMALL!
    ex2 = _TierAwareCrashExecutor(crash_on_large_extract=False)
    rt2 = SequentialWorkflowRuntime(
        config=cfg,
        llm_executor=ex2,
        tool_runner=W1ToolRunner(RetrievalToolRunner(retriever, top_k=2)),
        validator=validator,
        prompt_builder=build_workflow_prompt_builder(WorkflowKind.W1, packer),
    )
    final_state = rt2.run(
        wf,
        wf_input,
        checkpoint_store=SQLiteCheckpointStore(db_path),
        resume=True,
        corpus_hash=retriever.corpus.corpus_hash,
    )
    assert final_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert ex2.calls == [
        ("extract_thresholds", ModelTier.LARGE),
        ("draft_letter", ModelTier.SMALL),
    ]
    assert final_state.total_escalations == 1

    # Also verify a second workflow where SMALL draft_letter also fails respects preserved budget:
    tier_specs[ModelTier.SMALL] = {
        "extract_thresholds": MockResponseSpec(output_text="{bad json"),
        "draft_letter": MockResponseSpec(output_text="{bad draft json"),
    }
    wf_input2 = wf_input.model_copy(update={"run_id": "esc-crash-2"})
    ex3 = _TierAwareCrashExecutor(crash_on_large_extract=True)
    with pytest.raises(_SimulatedCrash):
        SequentialWorkflowRuntime(
            config=cfg,
            llm_executor=ex3,
            tool_runner=W1ToolRunner(RetrievalToolRunner(retriever, top_k=2)),
            validator=validator,
            prompt_builder=build_workflow_prompt_builder(WorkflowKind.W1, packer),
        ).run(
            wf,
            wf_input2,
            checkpoint_store=SQLiteCheckpointStore(db_path),
            corpus_hash=retriever.corpus.corpus_hash,
        )
    ex4 = _TierAwareCrashExecutor(crash_on_large_extract=False)
    exhausted_state = SequentialWorkflowRuntime(
        config=cfg,
        llm_executor=ex4,
        tool_runner=W1ToolRunner(RetrievalToolRunner(retriever, top_k=2)),
        validator=validator,
        prompt_builder=build_workflow_prompt_builder(WorkflowKind.W1, packer),
    ).run(
        wf,
        wf_input2,
        checkpoint_store=SQLiteCheckpointStore(db_path),
        resume=True,
        corpus_hash=retriever.corpus.corpus_hash,
    )
    assert exhausted_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert exhausted_state.total_escalations == 1
    assert "escalation budget exhausted" in (exhausted_state.terminal_reason or "").lower()
    assert ex4.calls == [
        ("extract_thresholds", ModelTier.LARGE),
        ("draft_letter", ModelTier.SMALL),
    ]


def test_strategy_f_request_tier_commitment_preserved_across_resume(tmp_path: Path) -> None:
    db_path = tmp_path / "strategy_f.db"
    cfg = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cost_model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=_w2_small_calibrations(),
        policy=CostPolicy(
            recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK, beta_penalty_z=0.0
        ),
    )

    ex1 = _TrackingMockExecutor(
        MockExecutor(step_specs=_MOCK_DEV_RESPONSES, single_model_residency=True),
        fail_calls_matching={"structured_summary": 1},
    )
    with pytest.raises(_SimulatedCrash):
        execute_workflow(
            workflow_kind=WorkflowKind.W2,
            run_id="f-resume-1",
            query="undergraduate borrowing limit days renewals",
            config=cfg,
            llm_executor=ex1,
            retriever=retriever,
            top_k=2,
            routing_strategy=RoutingStrategyId.F,
            router=AdaptiveRequestRouter(cost_model=cost_model),
            checkpoint_store=SQLiteCheckpointStore(db_path),
        )
    assert ex1.calls[0] == ("answer_with_citations", cfg.small_model.tag)
    ckpt = SQLiteCheckpointStore(db_path).load_checkpoint("f-resume-1")
    assert ckpt.cached_request_tier == ModelTier.SMALL

    # Even if a newly resumed Process 2 router observes LARGE resident (would flip step choice if
    # re-evaluated!), Strategy F must keep its committed SMALL tier for structured_summary.
    mock_resumed = MockExecutor(step_specs=_MOCK_DEV_RESPONSES, single_model_residency=True)
    mock_resumed.seed_resident(VERIFIED_LARGE_MODEL)
    ex2 = _TrackingMockExecutor(mock_resumed)
    resumed_state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="f-resume-1",
        query="undergraduate borrowing limit days renewals",
        config=cfg,
        llm_executor=ex2,
        retriever=retriever,
        top_k=2,
        routing_strategy=RoutingStrategyId.F,
        router=AdaptiveRequestRouter(cost_model=cost_model),
        checkpoint_store=SQLiteCheckpointStore(db_path),
        resume=True,
    )
    assert summary["terminal_outcome"] == "ANSWER"
    assert resumed_state.total_steps_executed == 4
    assert ex2.calls == [("structured_summary", cfg.small_model.tag)]
    assert summary["model_tier"] == "small"


def test_corrupted_incompatible_and_mismatched_checkpoints_rejected(tmp_path: Path) -> None:
    db_path = tmp_path / "tamper.db"
    cfg = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    store = SQLiteCheckpointStore(db_path)

    captured: list[WorkflowCheckpoint] = []
    execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="tamper-run-1",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True),
        retriever=retriever,
        top_k=2,
        fixed_model_tier=ModelTier.LARGE,
        expected_amount="55.00",
        checkpoint_store=store,
        on_checkpoint_saved=captured.append,
    )

    # 1. Missing run_id -> CheckpointNotFoundError; non-resume overwrite -> CheckpointMismatchError.
    with pytest.raises(CheckpointNotFoundError):
        store.load_checkpoint("missing-run-id")
    with pytest.raises(CheckpointMismatchError):
        execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id="tamper-run-1",
            query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            config=cfg,
            llm_executor=MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True),
            retriever=retriever,
            top_k=2,
            fixed_model_tier=ModelTier.LARGE,
            checkpoint_store=store,
            resume=False,
        )

    # 2. Plan hash / workflow / model digest / corpus / query / budget mismatches rejected.
    with pytest.raises(CheckpointMismatchError):
        store.load_checkpoint("tamper-run-1", expected_workflow=build_w2_workflow())
    with pytest.raises(CheckpointMismatchError):
        store.load_checkpoint("tamper-run-1", expected_corpus_hash="f" * 64)
    with pytest.raises(CheckpointMismatchError):
        store.load_checkpoint(
            "tamper-run-1",
            expected_config=cfg.model_copy(
                update={"large_model": cfg.large_model.model_copy(update={"digest": "0" * 64})}
            ),
        )
    with pytest.raises(CheckpointMismatchError):
        store.load_checkpoint(
            "tamper-run-1",
            expected_input=captured[-1].workflow_input.model_copy(
                update={"max_total_attempts": 18}
            ),
        )

    # 3. Tampering with DB state_json or normalized step row triggers CheckpointCorruptionError.
    tampered_db = tmp_path / "corrupt_row.db"
    tampered_db.write_bytes(db_path.read_bytes())
    with sqlite3.connect(tampered_db) as conn:
        conn.execute(
            "UPDATE workflow_runs SET terminal_reason = 'Tampered' WHERE run_id = 'tamper-run-1'"
        )
        conn.commit()
    with pytest.raises(CheckpointCorruptionError):
        SQLiteCheckpointStore(tampered_db).load_checkpoint("tamper-run-1")

    # 4. Incompatible schema version rejected cleanly.
    bad_ver_db = tmp_path / "old_schema.db"
    bad_ver_db.write_bytes(db_path.read_bytes())
    with sqlite3.connect(bad_ver_db) as conn:
        conn.execute("UPDATE checkpoint_schema SET schema_version = 'switchboard.checkpoint.v999'")
        conn.commit()
    with pytest.raises(CheckpointCompatibilityError):
        SQLiteCheckpointStore(bad_ver_db)

    # 5. Corrupt non-SQLite file rejected cleanly.
    garbage_db = tmp_path / "garbage.db"
    garbage_db.write_bytes(b"not a sqlite file at all!!!")
    with pytest.raises(CheckpointCorruptionError):
        SQLiteCheckpointStore(garbage_db)

    # 6. Secret patterns in payload refused cleanly before persistence (constructed dynamically).
    sec_store = SQLiteCheckpointStore(tmp_path / "secrets.db")
    secret_prefix = "AKIA"
    secret_ckpt = captured[-1].model_copy(
        update={
            "workflow_input": captured[-1].workflow_input.model_copy(
                update={"query": f"{secret_prefix}{'0' * 16} fake key"}
            )
        }
    )
    # Fix state/workflow consistency? Validate _assert_no_secrets via matching query check cleanly:
    with pytest.raises(CheckpointSecurityError):
        sec_store.save_checkpoint(secret_ckpt)


def test_cli_checkpoint_and_resume_with_cumulative_budget_and_terminal_preservation(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "cli_ckpt.db"
    out1 = StringIO()
    code1 = cli_main(
        [
            "run",
            "--workflow",
            "W2",
            "--query",
            "undergraduate borrowing limit days renewals",
            "--strategy",
            "B",
            "--run-id",
            "cli-ckpt-1",
            "--checkpoint-db",
            str(db_path),
            "--mock",
        ],
        stdout=out1,
    )
    assert code1 == 0
    s1 = json.loads(out1.getvalue())
    assert s1["terminal_outcome"] == "ANSWER"

    # Resume completed CLI checkpoint: zero extra work, exact preserved outcome.
    out2 = StringIO()
    code2 = cli_main(
        [
            "run",
            "--workflow",
            "W2",
            "--query",
            "undergraduate borrowing limit days renewals",
            "--strategy",
            "B",
            "--run-id",
            "cli-ckpt-1",
            "--checkpoint-db",
            str(db_path),
            "--resume",
            "--mock",
        ],
        stdout=out2,
    )
    assert code2 == 0
    s2 = json.loads(out2.getvalue())
    assert s2["terminal_outcome"] == "ANSWER"
    assert s2["execution_order"] == s1["execution_order"]
    assert s2["total_wall_ms"] == s1["total_wall_ms"]

    # Check schema version stored explicitly.
    loaded = SQLiteCheckpointStore(db_path).load_checkpoint("cli-ckpt-1")
    assert loaded.schema_version == CHECKPOINT_SCHEMA_VERSION


def test_cumulative_latency_budget_preserved_across_resume(tmp_path: Path) -> None:
    db_path = tmp_path / "latency_budget.db"
    cfg = build_p1b_simultaneous_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cost_model = AdaptiveCostModel(
        timings=stage0_p1_timings(),
        quality=_w2_small_calibrations(),
        policy=CostPolicy(
            recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK, beta_penalty_z=0.0
        ),
    )

    # Budget allows Step 1 + cold/small work cleanly (~10s), wait: interrupt after Step 2 (qa),
    # then manually bump committed prior_elapsed_ns near budget limit as if Epoch 1 took 9.5s.
    ex1 = _TrackingMockExecutor(
        MockExecutor(step_specs=_MOCK_DEV_RESPONSES),
        fail_calls_matching={"structured_summary": 1},
    )
    with pytest.raises(_SimulatedCrash):
        execute_workflow(
            workflow_kind=WorkflowKind.W2,
            run_id="lat-resume-1",
            query="undergraduate borrowing limit days renewals",
            config=cfg,
            llm_executor=ex1,
            retriever=retriever,
            top_k=2,
            routing_strategy=RoutingStrategyId.E,
            router=AdaptiveStepRouter(cost_model=cost_model),
            max_total_latency_ms=10_000.0,
            checkpoint_store=SQLiteCheckpointStore(db_path),
        )

    # Re-persist the checkpoint with realistic prior_elapsed_ns=9_500ms (still valid signed state).
    store = SQLiteCheckpointStore(db_path)
    ckpt = store.load_checkpoint("lat-resume-1")
    aged_ckpt = ckpt.model_copy(update={"prior_elapsed_ns": 9_500_000_000})
    store.save_checkpoint(aged_ckpt)

    ex2 = _TrackingMockExecutor(MockExecutor(step_specs=_MOCK_DEV_RESPONSES))
    resumed_state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="lat-resume-1",
        query="undergraduate borrowing limit days renewals",
        config=cfg,
        llm_executor=ex2,
        retriever=retriever,
        top_k=2,
        routing_strategy=RoutingStrategyId.E,
        router=AdaptiveStepRouter(cost_model=cost_model),
        max_total_latency_ms=10_000.0,
        checkpoint_store=store,
        resume=True,
    )
    assert resumed_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "budget" in summary["terminal_reason"].lower()
    assert ex2.calls == []  # Halted cleanly on remaining latency budget (~500ms < 3000ms).


def test_durability_pragmas_concurrent_resume_rejection_and_repeated_interruptions(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "hardened.db"
    store = SQLiteCheckpointStore(db_path)
    assert store.synchronous_mode == "FULL"
    with sqlite3.connect(db_path) as raw_conn:
        assert raw_conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"

    # 1. Active in-process and multi-store concurrent claim raises CheckpointConcurrencyError.
    cfg = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    store2 = SQLiteCheckpointStore(db_path)

    with store.claim_run("concurrent-run-1"), pytest.raises(CheckpointConcurrencyError):
        store2.claim_run("concurrent-run-1").__enter__()

    # Simulate an in-progress run attempting a concurrent resume during step execution.
    class _ConcurrentResumeAttemptExecutor:
        def __init__(self) -> None:
            self._mock = MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True)
            self.concurrent_rejected = False

        def observe_residency(self, model: Any) -> ResidencyObservation:
            return self._mock.observe_residency(model)

        def execute(self, request: InferenceRequest) -> InferenceResult:
            if request.step_id == "extract_thresholds":
                try:
                    execute_workflow(
                        workflow_kind=WorkflowKind.W1,
                        run_id="concurrent-run-2",
                        query=(
                            "Calculate medical condonation makeup lab fee for 2 missed "
                            "laboratories."
                        ),
                        config=cfg,
                        llm_executor=self._mock,
                        retriever=retriever,
                        top_k=2,
                        fixed_model_tier=ModelTier.LARGE,
                        checkpoint_store=SQLiteCheckpointStore(db_path),
                        resume=True,
                    )
                except CheckpointConcurrencyError:
                    self.concurrent_rejected = True
            return self._mock.execute(request)

        def close(self) -> None:
            self._mock.close()

    conc_exec = _ConcurrentResumeAttemptExecutor()
    state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="concurrent-run-2",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=conc_exec,
        retriever=retriever,
        top_k=2,
        fixed_model_tier=ModelTier.LARGE,
        expected_amount="55.00",
        checkpoint_store=store,
    )
    assert conc_exec.concurrent_rejected is True
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER

    # 2. Repeated interruptions across 3 epochs (crash before extract, crash before draft, resume).
    ex_e1 = _TrackingMockExecutor(
        MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True),
        fail_calls_matching={"extract_thresholds": 1},
    )
    with pytest.raises(_SimulatedCrash):
        execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id="multi-crash-1",
            query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            config=cfg,
            llm_executor=ex_e1,
            retriever=retriever,
            top_k=2,
            fixed_model_tier=ModelTier.LARGE,
            checkpoint_store=SQLiteCheckpointStore(db_path),
        )
    ckpt1 = SQLiteCheckpointStore(db_path).load_checkpoint("multi-crash-1")
    assert ckpt1.state.execution_order == ("retrieve_policy",)

    ex_e2 = _TrackingMockExecutor(
        MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True),
        fail_calls_matching={"draft_letter": 1},
    )
    with pytest.raises(_SimulatedCrash):
        execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id="multi-crash-1",
            query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            config=cfg,
            llm_executor=ex_e2,
            retriever=retriever,
            top_k=2,
            fixed_model_tier=ModelTier.LARGE,
            checkpoint_store=SQLiteCheckpointStore(db_path),
            resume=True,
        )
    ckpt2 = SQLiteCheckpointStore(db_path).load_checkpoint("multi-crash-1")
    assert ckpt2.state.execution_order == (
        "retrieve_policy",
        "extract_thresholds",
        "calculate_amount",
    )
    assert ckpt2.prior_elapsed_ns >= ckpt1.prior_elapsed_ns

    ex_e3 = _TrackingMockExecutor(
        MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True)
    )
    final_multi, summary_multi = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="multi-crash-1",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=ex_e3,
        retriever=retriever,
        top_k=2,
        fixed_model_tier=ModelTier.LARGE,
        expected_amount="55.00",
        checkpoint_store=SQLiteCheckpointStore(db_path),
        resume=True,
    )
    assert summary_multi["terminal_outcome"] == "ANSWER"
    assert summary_multi["calculated_amount"] == "55.00"
    assert summary_multi["draft_final_amount"] == "55.00"
    assert ex_e3.calls == [("draft_letter", cfg.large_model.tag)]
    assert final_multi.total_wall_ns >= ckpt2.prior_elapsed_ns

    # 3. Verify refusal_reason mismatch rejected cleanly on checkpoint load.
    refuse_store = SQLiteCheckpointStore(tmp_path / "refuse.db")
    execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="refuse-mismatch-1",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True),
        retriever=retriever,
        top_k=2,
        fixed_model_tier=ModelTier.LARGE,
        policy_allowed=False,
        refusal_reason="Reason A",
        checkpoint_store=refuse_store,
    )
    with pytest.raises(CheckpointMismatchError):
        execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id="refuse-mismatch-1",
            query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            config=cfg,
            llm_executor=MockExecutor(step_specs=_valid_w1_specs(), single_model_residency=True),
            retriever=retriever,
            top_k=2,
            fixed_model_tier=ModelTier.LARGE,
            policy_allowed=False,
            refusal_reason="Reason B",
            checkpoint_store=refuse_store,
            resume=True,
        )
