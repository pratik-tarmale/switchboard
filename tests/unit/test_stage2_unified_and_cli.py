"""Unit tests for Stage 2F unified pipeline, response_format config, and CLI."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from switchboard.cli import main as cli_main
from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionErrorKind,
    InferenceConfig,
    InferenceRequest,
    ModelTier,
    TaskTerminalOutcome,
)
from switchboard.executors import DeterministicBM25Retriever, MockExecutor, build_dev_corpus
from switchboard.executors.mock import MockResponseSpec, MockScenario
from switchboard.executors.ollama_transport import build_generate_payload
from switchboard.planner import WorkflowKind
from switchboard.runtime import SwitchboardWorkflowRunner, execute_workflow


def _w1_valid_mock_specs() -> dict[str, MockResponseSpec]:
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


def _w2_valid_mock_specs() -> dict[str, MockResponseSpec]:
    return {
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


def test_inference_config_response_format_and_payload() -> None:
    cfg_json = InferenceConfig(response_format="json")
    req_json = InferenceRequest(
        request_id="req-json",
        step_id="extract_thresholds",
        model=VERIFIED_SMALL_MODEL,
        prompt="Test prompt",
        config=cfg_json,
    )
    assert build_generate_payload(req_json)["format"] == "json"

    schema: dict[str, Any] = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
    }
    cfg_schema = InferenceConfig(response_format=schema)
    req_schema = InferenceRequest(
        request_id="req-schema",
        step_id="answer_with_citations",
        model=VERIFIED_LARGE_MODEL,
        prompt="Test prompt",
        config=cfg_schema,
    )
    assert build_generate_payload(req_schema)["format"] == schema

    req_none = InferenceRequest(
        request_id="req-none",
        step_id="answer_with_citations",
        model=VERIFIED_SMALL_MODEL,
        prompt="Test prompt",
        config=InferenceConfig(response_format=None),
    )
    assert "format" not in build_generate_payload(req_none)

    with pytest.raises(ValidationError):
        InferenceConfig(response_format={"padding": "x" * 5000})

    with pytest.raises(ValueError):
        InferenceConfig(response_format={"bad_float": float("nan")})


@pytest.mark.parametrize(
    ("workflow_kind", "tier", "regime", "expected_steps"),
    [
        (WorkflowKind.W1, ModelTier.SMALL, "P1-A", 5),
        (WorkflowKind.W1, ModelTier.LARGE, "P1-B", 5),
        (WorkflowKind.W2, ModelTier.SMALL, "P1-A", 4),
        (WorkflowKind.W2, ModelTier.LARGE, "P1-B", 4),
    ],
)
def test_unified_execute_workflow_w1_and_w2(
    workflow_kind: WorkflowKind,
    tier: ModelTier,
    regime: str,
    expected_steps: int,
) -> None:
    config = (
        build_p1b_simultaneous_residency_config()
        if regime == "P1-B"
        else build_p1a_single_residency_config()
    )
    specs = _w1_valid_mock_specs() if workflow_kind == WorkflowKind.W1 else _w2_valid_mock_specs()
    executor = MockExecutor(
        step_specs=specs,
        single_model_residency=(regime == "P1-A"),
    )
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    query = (
        "Calculate medical condonation makeup lab fee for 2 missed laboratories."
        if workflow_kind == WorkflowKind.W1
        else (
            "How many general circulation volumes can undergraduate students borrow and for how "
            "many calendar days?"
        )
    )
    state, summary = execute_workflow(
        workflow_kind=workflow_kind,
        run_id=f"unified-{workflow_kind.value}-{tier.value}-{regime}",
        query=query,
        config=config,
        llm_executor=executor,
        retriever=retriever,
        fixed_model_tier=tier,
        expected_amount="55.00" if workflow_kind == WorkflowKind.W1 else None,
    )
    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state.total_steps_executed == expected_steps
    assert summary["terminal_outcome"] == "ANSWER"
    assert summary["model_tier"] == tier.value
    assert len(executor.call_history) == 2
    for call in executor.call_history:
        assert call.model.tier == tier
        assert call.config.num_ctx == 2048
        assert call.config.response_format == "json"
        assert build_generate_payload(call)["format"] == "json"


def test_unified_runner_separates_infrastructure_timeout_from_task_outcome() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(
                scenario=MockScenario.TIMEOUT,
                error_message="deadline exceeded in mock executor",
            )
        }
    )
    runner = SwitchboardWorkflowRunner(
        workflow_kind=WorkflowKind.W1,
        config=config,
        llm_executor=executor,
        retriever=DeterministicBM25Retriever(build_dev_corpus()),
    )
    state = runner.run(
        run_id="unified-timeout-1",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        fixed_model_tier=ModelTier.SMALL,
    )
    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    extract_attempt = state.step_states["extract_thresholds"].attempts[-1]
    assert extract_attempt.error is not None
    assert extract_attempt.error.kind == ExecutionErrorKind.TIMEOUT
    assert len(executor.call_history) == 1
    assert executor.call_history[0].model.tier == ModelTier.SMALL


def test_unified_runner_enforces_tighter_step_and_attempt_budgets() -> None:
    config = build_p1a_single_residency_config()
    executor = MockExecutor(step_specs=_w1_valid_mock_specs())
    runner = SwitchboardWorkflowRunner(
        workflow_kind=WorkflowKind.W1,
        config=config,
        llm_executor=executor,
        retriever=DeterministicBM25Retriever(build_dev_corpus()),
    )
    state = runner.run(
        run_id="unified-budget-1",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        fixed_model_tier=ModelTier.SMALL,
        max_total_steps=2,
        max_total_attempts=2,
    )
    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert state.total_steps_executed == 0
    assert len(executor.call_history) == 0
    assert "max_total_steps=2" in (state.terminal_reason or "")


def test_cli_w1_w2_mock_and_flags(tmp_path: Path) -> None:
    out_file = tmp_path / "cli_w1.json"
    buf_w1 = io.StringIO()
    rc_w1 = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--mock",
            "--expected-amount",
            "55.00",
            "--output-json",
            str(out_file),
        ],
        stdout=buf_w1,
    )
    assert rc_w1 == 0
    payload_w1 = json.loads(buf_w1.getvalue())
    assert payload_w1["workflow_kind"] == "W1"
    assert payload_w1["terminal_outcome"] == "ANSWER"
    assert payload_w1["calculated_amount"] == "55.00"
    assert payload_w1["expected_amount"] == "55.00"
    assert json.loads(out_file.read_text(encoding="utf-8")) == payload_w1

    buf_w2 = io.StringIO()
    rc_w2 = cli_main(
        [
            "run",
            "--workflow",
            "W2",
            "--tier",
            "large",
            "--regime",
            "P1-B",
            "--format",
            "none",
            "--query",
            "How many general circulation volumes can undergraduate students borrow?",
            "--mock",
        ],
        stdout=buf_w2,
    )
    assert rc_w2 == 0
    payload_w2 = json.loads(buf_w2.getvalue())
    assert payload_w2["workflow_kind"] == "W2"
    assert payload_w2["model_tier"] == "large"
    assert payload_w2["terminal_outcome"] == "ANSWER"

    buf_refuse = io.StringIO()
    rc_refuse = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--deny-policy",
            "--refusal-reason",
            "Restricted PII request",
            "--mock",
        ],
        stdout=buf_refuse,
    )
    assert rc_refuse == 0
    assert json.loads(buf_refuse.getvalue())["terminal_outcome"] == "REFUSE"

    buf_abstain = io.StringIO()
    rc_abstain = cli_main(
        [
            "run",
            "--workflow",
            "W2",
            "--query",
            "Quantum entanglement gravity telescope orbital specs?",
            "--mock",
        ],
        stdout=buf_abstain,
    )
    assert rc_abstain == 0
    assert json.loads(buf_abstain.getvalue())["terminal_outcome"] == "ABSTAIN"
