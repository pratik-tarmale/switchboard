"""Stage 5B deterministic offline fault-injection and subprocess crash-recovery tests."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from switchboard.cli import _MOCK_DEV_RESPONSES
from switchboard.config import (
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionErrorKind,
    ModelTier,
    RoutingStrategyId,
    TaskTerminalOutcome,
)
from switchboard.executors import DeterministicBM25Retriever, MockExecutor, build_dev_corpus
from switchboard.executors.mock import MockResponseSpec
from switchboard.planner import StepLifecycleState, WorkflowKind
from switchboard.runtime import (
    FaultInjectingExecutor,
    FaultKind,
    FaultSpec,
    build_checkpoint_fault_hook,
    execute_workflow,
)
from switchboard.storage import SQLiteCheckpointStore

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CAL_PATH = _REPO_ROOT / "bench" / "results" / "stage4d_dev_calibration_20261207T090924Z.json"


def _cli_env() -> dict[str, str]:
    env = dict(os.environ)
    src_path = str(_REPO_ROOT / "src")
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{prev}" if prev else src_path
    return env


def _run_cli_subprocess(
    args: list[str], *, check: bool = False
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "switchboard", *args],
        cwd=_REPO_ROOT,
        env=_cli_env(),
        capture_output=True,
        text=True,
        timeout=30,
        check=check,
    )


def test_fault_spec_opt_in_contract_and_disabled_hook() -> None:
    default_spec = FaultSpec()
    assert default_spec.fault_kind == FaultKind.NONE
    assert build_checkpoint_fault_hook(default_spec) is None

    with pytest.raises(ValidationError):
        FaultSpec(fault_kind=FaultKind.MALFORMED_JSON)

    base = MockExecutor(step_specs=_MOCK_DEV_RESPONSES)
    wrapped = FaultInjectingExecutor(base, default_spec)
    cfg = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    _, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="opt-in-noop",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=wrapped,
        retriever=retriever,
        top_k=2,
        fixed_model_tier=ModelTier.LARGE,
        expected_amount="55.00",
    )
    assert summary["terminal_outcome"] == "ANSWER"
    assert wrapped.injected_events == []


@pytest.mark.parametrize("strategy", [RoutingStrategyId.D, RoutingStrategyId.E])
def test_fault1_malformed_json_triggers_bounded_small_to_large_escalation(
    strategy: RoutingStrategyId,
) -> None:
    cfg = build_p1b_simultaneous_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    # Mock SMALL+LARGE responses cleanly; inject deterministic malformed JSON only on Attempt 1.
    inner = MockExecutor(step_specs=_MOCK_DEV_RESPONSES)
    fault_exec = FaultInjectingExecutor(
        inner,
        FaultSpec(
            fault_kind=FaultKind.MALFORMED_JSON,
            target_step_id="extract_thresholds",
            target_attempt_number=1,
        ),
    )

    from switchboard.router import (
        AdaptiveCostModel,
        AdaptiveStepRouter,
        CostPolicy,
        RecoveryPolicyMode,
        load_quality_calibrations,
        stage0_p1_timings,
    )

    router: Any = None
    if strategy == RoutingStrategyId.E:
        cm = AdaptiveCostModel(
            timings=stage0_p1_timings(),
            quality=load_quality_calibrations(_CAL_PATH),
            policy=CostPolicy(
                recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
                beta_penalty_z=0.0,
            ),
        )
        router = AdaptiveStepRouter(cost_model=cm)

    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id=f"fault1-{strategy.value}",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=cfg,
        llm_executor=fault_exec,
        retriever=retriever,
        top_k=2,
        routing_strategy=strategy,
        router=router,
        expected_amount="55.00",
    )
    assert summary["terminal_outcome"] == "ANSWER"
    assert summary["total_escalations"] == 1
    assert state.step_states["extract_thresholds"].attempts[0].final_state == (
        StepLifecycleState.ESCALATION_PENDING
    )
    assert fault_exec.injected_events == ["malformed_json:extract_thresholds:attempt=1"]


@pytest.mark.parametrize(
    ("fault_kind", "expected_err"),
    [
        (FaultKind.MODEL_UNAVAILABLE, ExecutionErrorKind.MODEL_UNAVAILABLE),
        (FaultKind.TIMEOUT, ExecutionErrorKind.TIMEOUT),
    ],
)
def test_fault3_model_unavailable_and_timeout_halt_failed_without_escalation(
    tmp_path: Path,
    fault_kind: FaultKind,
    expected_err: ExecutionErrorKind,
) -> None:
    cfg = build_p1b_simultaneous_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    db_path = tmp_path / f"fault3_{fault_kind.value}.db"
    fault_exec = FaultInjectingExecutor(
        MockExecutor(step_specs=_MOCK_DEV_RESPONSES),
        FaultSpec(
            fault_kind=fault_kind,
            target_step_id="answer_with_citations",
            target_attempt_number=1,
        ),
    )

    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id=f"fault3-{fault_kind.value}",
        query="undergraduate borrowing limit days renewals",
        config=cfg,
        llm_executor=fault_exec,
        retriever=retriever,
        top_k=2,
        routing_strategy=RoutingStrategyId.D,
        checkpoint_store=SQLiteCheckpointStore(db_path),
    )
    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert state.total_escalations == 0  # Infra errors never escalate SMALL -> LARGE.
    assert state.step_states["retrieve_passages"].state == StepLifecycleState.SUCCEEDED
    failed_att = state.step_states["answer_with_citations"].attempts[-1]
    assert failed_att.error is not None
    assert failed_att.error.kind == expected_err
    assert summary["total_attempts"] == 2
    # Checkpoint preserves completed FAILED state without re-execution on resume.
    reloaded = SQLiteCheckpointStore(db_path).load_checkpoint(f"fault3-{fault_kind.value}")
    assert reloaded.state.terminal_outcome == TaskTerminalOutcome.FAILED


def test_fault2_actual_subprocess_kill_restart_and_budget_bypass_guard(tmp_path: Path) -> None:
    db_path = tmp_path / "subprocess_recovery.db"
    # 1. Baseline uninterrupted W1 run (for output comparison).
    base_res = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "B",
            "--run-id",
            "subproc-base-w1",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--mock",
        ],
        check=True,
    )
    base_summary = json.loads(base_res.stdout)
    assert base_summary["terminal_outcome"] == "ANSWER"

    # 2. Subprocess #1 commits retrieve_policy + extract_thresholds, then dies via os._exit(137).
    crash_res = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "B",
            "--run-id",
            "subproc-kill-w1",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--checkpoint-db",
            str(db_path),
            "--fault-inject",
            "kill_after_commit",
            "--fault-step",
            "extract_thresholds",
            "--mock",
        ]
    )
    assert crash_res.returncode == 137
    assert "os._exit(137)" in crash_res.stderr

    mid_ckpt = SQLiteCheckpointStore(db_path).load_checkpoint("subproc-kill-w1")
    assert mid_ckpt.state.execution_order == ("retrieve_policy", "extract_thresholds")

    # 3. Retry-budget bypass attempt on resume fails loudly (exit != 0, CheckpointMismatchError).
    bypass_res = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "B",
            "--run-id",
            "subproc-kill-w1",
            "--top-k",
            "2",
            "--max-attempts",
            "18",
            "--checkpoint-db",
            str(db_path),
            "--resume",
            "--mock",
        ]
    )
    assert bypass_res.returncode != 0
    assert "conflicts with checkpoint" in bypass_res.stderr

    # 4. Valid Subprocess #2 resumes cleanly from durable SQLite without repeating Steps 1-2.
    resume_res = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "B",
            "--run-id",
            "subproc-kill-w1",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--checkpoint-db",
            str(db_path),
            "--resume",
            "--mock",
        ],
        check=True,
    )
    resumed_summary = json.loads(resume_res.stdout)
    assert resumed_summary["terminal_outcome"] == "ANSWER"
    assert resumed_summary["calculated_amount"] == base_summary["calculated_amount"]
    assert resumed_summary["draft_final_amount"] == base_summary["draft_final_amount"]
    assert resumed_summary["execution_order"] == base_summary["execution_order"]
    assert resumed_summary["total_attempts"] == base_summary["total_attempts"]

    # 5. Strategy F subprocess crash + resume with real calibration preserves committed tier.
    f_db = tmp_path / "subproc_f.db"
    f_crash = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W2",
            "--query",
            "undergraduate borrowing limit days renewals",
            "--strategy",
            "F",
            "--calibration-json",
            str(_CAL_PATH),
            "--recovery-policy",
            "strict_or_large_fallback",
            "--run-id",
            "subproc-kill-f",
            "--top-k",
            "2",
            "--checkpoint-db",
            str(f_db),
            "--fault-inject",
            "kill_after_commit",
            "--fault-step",
            "answer_with_citations",
            "--mock",
        ]
    )
    assert f_crash.returncode == 137

    f_resume = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W2",
            "--query",
            "undergraduate borrowing limit days renewals",
            "--strategy",
            "F",
            "--calibration-json",
            str(_CAL_PATH),
            "--recovery-policy",
            "strict_or_large_fallback",
            "--run-id",
            "subproc-kill-f",
            "--top-k",
            "2",
            "--checkpoint-db",
            str(f_db),
            "--resume",
            "--mock",
        ],
        check=True,
    )
    f_summary = json.loads(f_resume.stdout)
    assert f_summary["terminal_outcome"] == "ANSWER"
    assert f_summary["model_tier"] == "large"
    assert f_summary["cost_selections"][0]["selected_tier"] == "large"
    assert len(f_summary["cost_selections"]) == 1  # F did not re-run upfront evaluate_request.


def test_fault2_external_sigkill_process_kill_and_resume(tmp_path: Path) -> None:
    """Terminate live subprocess externally via proc.kill() after durable commit stderr marker."""
    db_path = tmp_path / "ext_kill.db"
    # Slow MockExecutor slightly or hold on Step 2? Simulate clean child holding after commit
    # by launching CLI via helper wrapper that pauses after emitting commit marker for draft_letter.
    helper_code = (
        "import json, sys, time\n"
        "from pathlib import Path\n"
        "from switchboard.config import build_p1a_single_residency_config\n"
        "from switchboard.contracts import RoutingStrategyId\n"
        "from switchboard.executors import (\n"
        "    DeterministicBM25Retriever, MockExecutor, build_dev_corpus\n"
        ")\n"
        "from switchboard.planner import WorkflowKind\n"
        "from switchboard.runtime import execute_workflow\n"
        "from switchboard.storage import SQLiteCheckpointStore\n"
        "from tests.faults.test_stage5b_fault_injection import _MOCK_DEV_RESPONSES\n"
        "class SlowOnDraft(MockExecutor):\n"
        "    def execute(self, request):\n"
        "        if request.step_id == 'draft_letter':\n"
        "            sys.stderr.write('[READY_TO_KILL]\\n'); sys.stderr.flush()\n"
        "            time.sleep(10)\n"
        "        return super().execute(request)\n"
        "ex = SlowOnDraft(step_specs=dict(_MOCK_DEV_RESPONSES))\n"
        "ret = DeterministicBM25Retriever(build_dev_corpus())\n"
        "execute_workflow(workflow_kind=WorkflowKind.W1, run_id='ext-kill-1', "
        "query='Calculate medical condonation makeup lab fee for 2 missed laboratories.', "
        "config=build_p1a_single_residency_config(), llm_executor=ex, retriever=ret, "
        "top_k=2, routing_strategy=RoutingStrategyId.B, "
        "checkpoint_store=SQLiteCheckpointStore(sys.argv[1]))\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", helper_code, str(db_path)],
        cwd=_REPO_ROOT,
        env=_cli_env(),
        stderr=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stderr is not None
        saw_marker = False
        for line in proc.stderr:
            if "[READY_TO_KILL]" in line:
                saw_marker = True
                break
        assert saw_marker is True
        proc.kill()
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()

    # External SIGKILL/TerminateProcess immediately drops advisory OS lock -> resume succeeds!
    resumed = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "B",
            "--run-id",
            "ext-kill-1",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--checkpoint-db",
            str(db_path),
            "--resume",
            "--mock",
        ],
        check=True,
    )
    summary = json.loads(resumed.stdout)
    assert summary["terminal_outcome"] == "ANSWER"
    assert summary["draft_final_amount"] == "55.00"
    # Verify non-zero mock spec didn't rely on unused import.
    assert isinstance(MockResponseSpec().output_text, str)


def test_fault2_concurrent_subprocess_resume_conflict_rejected(tmp_path: Path) -> None:
    """Two live OS processes racing on the same run_id must fail fast without duplicate steps."""
    db_path = tmp_path / "concurrent_subproc.db"
    holder_code = (
        "import sys, time\n"
        "from switchboard.cli import _MOCK_DEV_RESPONSES\n"
        "from switchboard.config import build_p1a_single_residency_config\n"
        "from switchboard.contracts import RoutingStrategyId\n"
        "from switchboard.executors import (\n"
        "    DeterministicBM25Retriever, MockExecutor, build_dev_corpus\n"
        ")\n"
        "from switchboard.planner import WorkflowKind\n"
        "from switchboard.runtime import execute_workflow\n"
        "from switchboard.storage import SQLiteCheckpointStore\n"
        "class PauseOnDraft(MockExecutor):\n"
        "    def execute(self, request):\n"
        "        if request.step_id == 'draft_letter':\n"
        "            sys.stderr.write('[READY_TO_CONTEND]\\n'); sys.stderr.flush()\n"
        "            time.sleep(2.5)\n"
        "        return super().execute(request)\n"
        "ex = PauseOnDraft(step_specs=dict(_MOCK_DEV_RESPONSES))\n"
        "ret = DeterministicBM25Retriever(build_dev_corpus())\n"
        "state, _ = execute_workflow(\n"
        "    workflow_kind=WorkflowKind.W1,\n"
        "    run_id='subproc-conc-1',\n"
        "    query='Calculate medical condonation makeup lab fee for 2 missed laboratories.',\n"
        "    config=build_p1a_single_residency_config(),\n"
        "    llm_executor=ex,\n"
        "    retriever=ret,\n"
        "    top_k=2,\n"
        "    routing_strategy=RoutingStrategyId.B,\n"
        "    expected_amount='55.00',\n"
        "    checkpoint_store=SQLiteCheckpointStore(sys.argv[1]),\n"
        ")\n"
        "print(state.terminal_outcome.value)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", holder_code, str(db_path)],
        cwd=_REPO_ROOT,
        env=_cli_env(),
        stderr=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stderr is not None
        saw_marker = False
        for line in proc.stderr:
            if "[READY_TO_CONTEND]" in line:
                saw_marker = True
                break
        assert saw_marker is True

        contender = _run_cli_subprocess(
            [
                "run",
                "--workflow",
                "W1",
                "--query",
                "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
                "--strategy",
                "B",
                "--run-id",
                "subproc-conc-1",
                "--top-k",
                "2",
                "--expected-amount",
                "55.00",
                "--checkpoint-db",
                str(db_path),
                "--resume",
                "--mock",
            ]
        )
        assert contender.returncode != 0
        err_lower = contender.stderr.lower()
        assert "already active" in err_lower or "lock" in err_lower

        stdout, stderr = proc.communicate(timeout=20)
        assert proc.returncode == 0, stderr
        assert stdout.strip() == "ANSWER"
    finally:
        if proc.poll() is None:
            proc.kill()

    final_ckpt = SQLiteCheckpointStore(db_path).load_checkpoint("subproc-conc-1")
    assert len(final_ckpt.state.step_states["extract_thresholds"].attempts) == 1
    assert len(final_ckpt.state.step_states["draft_letter"].attempts) == 1


def test_fault2_repeated_subprocess_interruption_and_escalation_pending_budget(
    tmp_path: Path,
) -> None:
    """Crash after ESCALATION_PENDING commit, crash again after calculate, then complete."""
    db_path = tmp_path / "repeated_esc_crash.db"

    # Epoch 1: Fault 1 (malformed_json) forces extract_thresholds Attempt 1 -> ESCALATION_PENDING,
    # and on_checkpoint_saved immediately kills subprocess via os._exit(137).
    epoch1_code = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from switchboard.cli import _MOCK_DEV_RESPONSES\n"
        "from switchboard.config import build_p1b_simultaneous_residency_config\n"
        "from switchboard.contracts import RoutingStrategyId\n"
        "from switchboard.executors import (\n"
        "    DeterministicBM25Retriever, MockExecutor, build_dev_corpus\n"
        ")\n"
        "from switchboard.planner import StepLifecycleState, WorkflowKind\n"
        "from switchboard.router import (\n"
        "    AdaptiveCostModel, AdaptiveStepRouter, CostPolicy, RecoveryPolicyMode,\n"
        "    load_quality_calibrations, stage0_p1_timings\n"
        ")\n"
        "from switchboard.runtime import (\n"
        "    FaultInjectingExecutor, FaultKind, FaultSpec, execute_workflow\n"
        ")\n"
        "from switchboard.storage import SQLiteCheckpointStore\n"
        "cal = load_quality_calibrations(Path(sys.argv[2]))\n"
        "cm = AdaptiveCostModel(\n"
        "    timings=stage0_p1_timings(), quality=cal,\n"
        "    policy=CostPolicy(\n"
        "        recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK, beta_penalty_z=0.0\n"
        "    ),\n"
        ")\n"
        "fexec = FaultInjectingExecutor(\n"
        "    MockExecutor(step_specs=dict(_MOCK_DEV_RESPONSES)),\n"
        "    FaultSpec(\n"
        "        fault_kind=FaultKind.MALFORMED_JSON,\n"
        "        target_step_id='extract_thresholds',\n"
        "        target_attempt_number=1,\n"
        "    ),\n"
        ")\n"
        "def kill_on_esc(ckpt):\n"
        "    rec = ckpt.state.step_states.get('extract_thresholds')\n"
        "    if rec is not None and rec.state == StepLifecycleState.ESCALATION_PENDING:\n"
        "        os._exit(137)\n"
        "execute_workflow(\n"
        "    workflow_kind=WorkflowKind.W1,\n"
        "    run_id='subproc-rep-esc-1',\n"
        "    query='Calculate medical condonation makeup lab fee for 2 missed laboratories.',\n"
        "    config=build_p1b_simultaneous_residency_config(),\n"
        "    llm_executor=fexec,\n"
        "    retriever=DeterministicBM25Retriever(build_dev_corpus()),\n"
        "    top_k=2,\n"
        "    routing_strategy=RoutingStrategyId.E,\n"
        "    router=AdaptiveStepRouter(cost_model=cm),\n"
        "    max_escalations=1,\n"
        "    expected_amount='55.00',\n"
        "    checkpoint_store=SQLiteCheckpointStore(sys.argv[1]),\n"
        "    on_checkpoint_saved=kill_on_esc,\n"
        ")\n"
    )
    ep1 = subprocess.run(
        [sys.executable, "-c", epoch1_code, str(db_path), str(_CAL_PATH)],
        cwd=_REPO_ROOT,
        env=_cli_env(),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert ep1.returncode == 137

    ckpt1 = SQLiteCheckpointStore(db_path).load_checkpoint("subproc-rep-esc-1")
    assert ckpt1.state.step_states["retrieve_policy"].state == StepLifecycleState.SUCCEEDED
    assert (
        ckpt1.state.step_states["extract_thresholds"].state == StepLifecycleState.ESCALATION_PENDING
    )
    assert ckpt1.state.total_escalations == 1
    assert ckpt1.total_attempts_used == 2
    att1_before = ckpt1.state.step_states["extract_thresholds"].attempts[0]

    # Epoch 2: CLI --resume completes extract_thresholds Attempt 2 (LARGE) + calculate_amount,
    # then dies via os._exit(137) after committing calculate_amount.
    ep2 = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "E",
            "--regime",
            "P1-B",
            "--calibration-json",
            str(_CAL_PATH),
            "--recovery-policy",
            "beta_or_large_fallback",
            "--beta-penalty-z",
            "0.0",
            "--max-escalations",
            "1",
            "--run-id",
            "subproc-rep-esc-1",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--checkpoint-db",
            str(db_path),
            "--fault-inject",
            "kill_after_commit",
            "--fault-step",
            "calculate_amount",
            "--resume",
            "--mock",
        ]
    )
    assert ep2.returncode == 137

    ckpt2 = SQLiteCheckpointStore(db_path).load_checkpoint("subproc-rep-esc-1")
    assert ckpt2.state.execution_order == (
        "retrieve_policy",
        "extract_thresholds",
        "calculate_amount",
    )
    assert len(ckpt2.state.step_states["extract_thresholds"].attempts) == 2
    assert ckpt2.state.step_states["extract_thresholds"].attempts[0] == att1_before
    assert ckpt2.prior_elapsed_ns > ckpt1.prior_elapsed_ns

    # Epoch 3: CLI --resume finishes remaining draft_letter + validate_letter cleanly.
    ep3 = _run_cli_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "E",
            "--regime",
            "P1-B",
            "--calibration-json",
            str(_CAL_PATH),
            "--recovery-policy",
            "beta_or_large_fallback",
            "--beta-penalty-z",
            "0.0",
            "--max-escalations",
            "1",
            "--run-id",
            "subproc-rep-esc-1",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--checkpoint-db",
            str(db_path),
            "--resume",
            "--mock",
        ],
        check=True,
    )
    final_sum = json.loads(ep3.stdout)
    assert final_sum["terminal_outcome"] == "ANSWER"
    assert final_sum["calculated_amount"] == "55.00"
    assert final_sum["draft_final_amount"] == "55.00"
    assert final_sum["total_escalations"] == 1
    assert final_sum["total_attempts"] == 6
    assert final_sum["total_wall_ms"] >= round(ckpt2.prior_elapsed_ns / 1_000_000, 3)


def test_stage5b_aggregate_recomputation() -> None:
    from bench.runner.run_stage5b_fault_experiments import compute_stage5b_aggregates

    agg = compute_stage5b_aggregates(
        [
            {
                "exec_mode": "offline_mock",
                "scenario_group": "fault2_checkpoint_resume",
                "terminal_outcome": "ANSWER",
                "recovery_success": True,
                "total_wall_ms": 120.0,
                "recovery_wall_ms": 60.0,
                "repeated_steps": 0,
                "avoided_inference_calls": 1,
                "avoided_tokens_estimate": 192,
                "total_prompt_eval_tokens": 256,
                "total_eval_tokens": 128,
                "output_matches_uninterrupted": True,
                "checkpoint_overhead_ms": None,
            }
        ]
    )
    entry = agg["offline_mock:fault2_checkpoint_resume"]
    assert entry["recovered_count"] == 1
    assert entry["repeated_steps_total"] == 0
    assert entry["avoided_inference_calls_total"] == 1
    assert entry["avoided_tokens_estimate_total"] == 192
    assert entry["output_matches_count"] == 1


def test_stage5b_audit_supplement_helpers_and_recomputation() -> None:
    from bench.runner.run_stage5b_audit_supplement import (
        check_ground_truth_correctness,
        compute_audit_summary,
        wilson_ci_95,
    )

    ci = wilson_ci_95(26, 26)
    assert ci["rate"] == 1.0
    assert ci["ci_low"] == 0.8713
    assert check_ground_truth_correctness(
        "W1",
        {"terminal_outcome": "ANSWER", "calculated_amount": "55.00", "draft_final_amount": "55.00"},
    )[0]
    assert check_ground_truth_correctness(
        "W2",
        {
            "terminal_outcome": "ANSWER",
            "answer": "Up to 6 volumes for 14 calendar days.",
            "summary": "6 volumes, 14 calendar days.",
            "key_points": ["6 volumes", "14 days"],
            "verified_citations": ["w2_library_guide_v1#w2_lib_p0"],
        },
    )[0]
    assert not check_ground_truth_correctness(
        "W2",
        {
            "terminal_outcome": "ANSWER",
            "answer": "Uncertain.",
            "summary": "Uncertain.",
            "key_points": ["None"],
            "verified_citations": ["w2_library_guide_v1#w2_lib_p0"],
        },
    )[0]
    summary = compute_audit_summary(
        [
            {
                "exec_mode": "offline_mock",
                "cell_id": "c1",
                "scenario_group": "fault2_uninterrupted_no_ckpt",
                "repeat_idx": 1,
                "terminal_outcome": "ANSWER",
                "recovery_success": True,
                "task_correct": True,
                "total_inproc_wall_ms": 10.0,
                "total_two_subproc_wall_ms": 100.0,
                "repeated_steps": 0,
            },
            {
                "exec_mode": "offline_mock",
                "cell_id": "c1",
                "scenario_group": "fault2_uninterrupted_with_ckpt",
                "repeat_idx": 1,
                "terminal_outcome": "ANSWER",
                "recovery_success": True,
                "task_correct": True,
                "total_inproc_wall_ms": 50.0,
                "total_two_subproc_wall_ms": 140.0,
                "repeated_steps": 0,
            },
            {
                "exec_mode": "offline_mock",
                "cell_id": "c1",
                "scenario_group": "fault2_checkpoint_resume",
                "repeat_idx": 1,
                "terminal_outcome": "ANSWER",
                "recovery_success": True,
                "task_correct": True,
                "total_inproc_wall_ms": 40.0,
                "total_two_subproc_wall_ms": 200.0,
                "repeated_steps": 0,
            },
            {
                "exec_mode": "offline_mock",
                "cell_id": "c1",
                "scenario_group": "fault2_restart_from_scratch",
                "repeat_idx": 1,
                "terminal_outcome": "ANSWER",
                "recovery_success": True,
                "task_correct": True,
                "total_inproc_wall_ms": 20.0,
                "total_two_subproc_wall_ms": 180.0,
                "repeated_steps": 2,
            },
        ]
    )
    assert (
        summary["paired_comparisons"]["offline_mock:c1"]["checkpoint_overhead_inproc_ms"]["mean"]
        == 40.0
    )
    assert (
        summary["paired_comparisons"]["offline_mock:c1"]["resume_minus_restart_inproc_ms"]["mean"]
        == 20.0
    )
