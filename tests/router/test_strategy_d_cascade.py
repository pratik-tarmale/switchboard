"""Stage 3B deterministic offline tests for Strategy D cascade routing."""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field

import pytest
from pydantic import ValidationError

from switchboard.cli import main as cli_main
from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
)
from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceRequest,
    InferenceResult,
    ModelTier,
    ResidencyRegime,
    RoutingStrategyId,
    TaskTerminalOutcome,
    TelemetrySource,
    TimingAndTokenTelemetry,
)
from switchboard.executors import DeterministicBM25Retriever, MockExecutor, build_dev_corpus
from switchboard.executors.mock import MockResponseSpec, MockScenario
from switchboard.planner import (
    StepLifecycleState,
    WorkflowExecutionState,
    WorkflowKind,
)
from switchboard.resource_guard import (
    GpuVramSnapshot,
    HostRamSnapshot,
    ResourceDecisionReason,
    ResourceGuard,
)
from switchboard.router import CascadeRouter, build_router
from switchboard.runtime import execute_workflow


def _w1_extract_valid() -> str:
    return json.dumps(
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


def _w1_draft_valid() -> str:
    return json.dumps(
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


def _w2_qa_valid() -> str:
    return json.dumps(
        {
            "citations": ["w2_library_guide_v1#w2_lib_p0"],
            "answer": (
                "Undergraduate students may borrow up to 6 general circulation volumes for "
                "14 calendar days with up to 2 online renewals."
            ),
            "claimed_numbers": ["6", "14", "2"],
        }
    )


def _w2_summary_valid() -> str:
    return json.dumps(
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


@dataclass
class _TierAwareMockExecutor:
    """Deterministic mock executor routing scripted responses by `(step_id, ModelTier)`."""

    responses: dict[tuple[str, ModelTier], MockResponseSpec]
    single_model_residency: bool = True
    call_history: list[InferenceRequest] = field(default_factory=list)
    _small_mock: MockExecutor = field(default_factory=MockExecutor)
    _large_mock: MockExecutor = field(default_factory=MockExecutor)

    def execute(self, request: InferenceRequest) -> InferenceResult:
        self.call_history.append(request)
        spec = self.responses[(request.step_id, request.model.tier)]
        sub = MockExecutor(
            default_spec=spec,
            single_model_residency=self.single_model_residency,
        )
        # Mirror current residency into sub-mock cleanly from last call on same tier.
        if (
            self.single_model_residency
            and len(self.call_history) > 1
            and self.call_history[-2].model.tier == request.model.tier
        ):
            sub.seed_resident(request.model)
        return sub.execute(request)


@dataclass(frozen=True)
class _FixedRamProvider:
    avail_bytes: int

    def read_ram(self) -> HostRamSnapshot:
        return HostRamSnapshot(
            avail_bytes=self.avail_bytes,
            total_bytes=16 * 1024**3,
            memory_load_pct=60,
            probe_wall_ns=10_000,
        )


@dataclass(frozen=True)
class _FixedVramProvider:
    free_mib: int

    def read_vram(self) -> GpuVramSnapshot:
        return GpuVramSnapshot(
            free_mib=self.free_mib,
            used_mib=8188 - self.free_mib,
            total_mib=8188,
            probe_wall_ns=15_000,
        )


def test_strategy_d_succeeds_on_small_without_escalation() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    executor = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(
                output_text=_w1_extract_valid(),
                prompt_tokens=500,
                eval_tokens=80,
            ),
            ("draft_letter", ModelTier.SMALL): MockResponseSpec(
                output_text=_w1_draft_valid(),
                prompt_tokens=600,
                eval_tokens=110,
            ),
        }
    )

    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-small-ok",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=config,
        llm_executor=executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
        expected_amount="55.00",
    )

    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state.routing_strategy == RoutingStrategyId.D
    assert state.total_escalations == 0
    assert summary["total_escalations"] == 0
    assert summary["total_attempts"] == 5
    assert summary["calculated_amount"] == "55.00"
    assert summary["total_prompt_eval_tokens"] == 1100
    assert summary["total_eval_tokens"] == 190
    assert [req.model.tier for req in executor.call_history] == [ModelTier.SMALL, ModelTier.SMALL]
    for step_id in ("extract_thresholds", "draft_letter"):
        assert len(state.step_states[step_id].attempts) == 1
        assert summary["steps"][step_id]["escalated"] is False


@pytest.mark.parametrize(
    ("failure_output", "expected_category"),
    [
        (f"```json\n{_w1_draft_valid()}\n```", "schema_error"),
        (
            json.dumps(
                {
                    "citations": ["w1_attendance_policy_v1#invented_p99"],
                    "final_amount": "55.00",
                    "letter_text": "Fee is 55.00 USD.",
                }
            ),
            "citation_error",
        ),
        (
            json.dumps(
                {
                    "citations": ["w1_attendance_policy_v1#w1_att_p1"],
                    "final_amount": "100.00",
                    "letter_text": "Fee is 100.00 USD.",
                }
            ),
            "arithmetic_mismatch",
        ),
    ],
)
def test_strategy_d_escalates_once_on_approved_validation_failure_and_preserves_telemetry(
    failure_output: str,
    expected_category: str,
) -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    executor = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(
                output_text=_w1_extract_valid(),
                prompt_tokens=500,
                eval_tokens=80,
                cold_load_ns=1_200_000_000,
            ),
            ("draft_letter", ModelTier.SMALL): MockResponseSpec(
                output_text=failure_output,
                prompt_tokens=600,
                eval_tokens=90,
                warm_load_ns=12_000_000,
            ),
            ("draft_letter", ModelTier.LARGE): MockResponseSpec(
                output_text=_w1_draft_valid(),
                prompt_tokens=600,
                eval_tokens=105,
                cold_load_ns=4_400_000_000,
            ),
        }
    )

    state, summary = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id=f"d-esc-{expected_category}",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=config,
        llm_executor=executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
        expected_amount="55.00",
    )

    assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state.total_escalations == 1
    assert summary["total_escalations"] == 1
    assert summary["total_attempts"] == 6
    assert summary["calculated_amount"] == "55.00"
    assert summary["draft_final_amount"] == "55.00"
    assert [req.model.tier for req in executor.call_history] == [
        ModelTier.SMALL,
        ModelTier.SMALL,
        ModelTier.LARGE,
    ]

    # Failed SMALL attempt tokens/reasons/routing + escalated LARGE load/tokens are all preserved.
    assert summary["total_prompt_eval_tokens"] == 500 + 600 + 600
    assert summary["total_eval_tokens"] == 80 + 90 + 105
    assert len(summary["validation_failures"]) == 1
    assert expected_category in summary["validation_failures"][0]["message"]

    draft_rec = state.step_states["draft_letter"]
    assert draft_rec.state == StepLifecycleState.SUCCEEDED
    assert len(draft_rec.attempts) == 2

    att1, att2 = draft_rec.attempts[0], draft_rec.attempts[1]
    assert att1.final_state == StepLifecycleState.ESCALATION_PENDING
    assert att1.state_history == (
        StepLifecycleState.PENDING,
        StepLifecycleState.READY,
        StepLifecycleState.RUNNING,
        StepLifecycleState.VALIDATING,
        StepLifecycleState.ESCALATION_PENDING,
    )
    assert att1.model_tag == VERIFIED_SMALL_MODEL.tag
    assert att1.routing_decision is not None
    assert att1.routing_decision.selected_tier == ModelTier.SMALL
    assert att1.validator_passed is False

    assert att2.final_state == StepLifecycleState.SUCCEEDED
    assert att2.state_history == (
        StepLifecycleState.ESCALATION_PENDING,
        StepLifecycleState.READY,
        StepLifecycleState.RUNNING,
        StepLifecycleState.VALIDATING,
        StepLifecycleState.SUCCEEDED,
    )
    assert att2.model_tag == VERIFIED_LARGE_MODEL.tag
    assert att2.routing_decision is not None
    assert att2.routing_decision.selected_tier == ModelTier.LARGE
    assert expected_category in att2.routing_decision.reason
    assert att2.inference_result is not None
    assert att2.inference_result.telemetry.load_duration_ns == 4_400_000_000

    step_sum = summary["steps"]["draft_letter"]
    assert step_sum["attempt_count"] == 2
    assert step_sum["escalated"] is True
    assert len(step_sum["attempts"]) == 2
    assert step_sum["attempts"][0]["inference"]["eval_count"] == 90
    assert step_sum["attempts"][1]["inference"]["load_duration_ms"] == 4400.0

    # Roundtrip deserialization preserves all Strategy D invariants.
    assert WorkflowExecutionState.model_validate_json(state.model_dump_json()) == state


def test_strategy_d_w2_escalates_on_factual_support_error_and_stops_if_large_also_fails() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    query = (
        "How many general circulation volumes can undergraduate students borrow and for how "
        "many calendar days?"
    )

    bad_qa_unsupported_number = json.dumps(
        {
            "citations": ["w2_library_guide_v1#w2_lib_p0"],
            "answer": "Students can borrow up to 99 books for 14 days.",
            "claimed_numbers": ["99", "14"],
        }
    )

    ok_executor = _TierAwareMockExecutor(
        responses={
            ("answer_with_citations", ModelTier.SMALL): MockResponseSpec(
                output_text=bad_qa_unsupported_number,
                prompt_tokens=400,
                eval_tokens=60,
            ),
            ("answer_with_citations", ModelTier.LARGE): MockResponseSpec(
                output_text=_w2_qa_valid(),
                prompt_tokens=400,
                eval_tokens=70,
            ),
            ("structured_summary", ModelTier.SMALL): MockResponseSpec(
                output_text=_w2_summary_valid(),
                prompt_tokens=450,
                eval_tokens=75,
            ),
        }
    )
    ok_state, ok_summary = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="d-w2-esc-ok",
        query=query,
        config=config,
        llm_executor=ok_executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
    )
    assert ok_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert ok_state.total_escalations == 1
    assert ok_summary["total_attempts"] == 5
    assert [req.model.tier for req in ok_executor.call_history] == [
        ModelTier.SMALL,
        ModelTier.LARGE,
        ModelTier.SMALL,
    ]
    assert "factual_support_error" in ok_summary["validation_failures"][0]["message"]

    # Bounded to 1 escalation per step: if LARGE also fails, halt cleanly as FAILED.
    fail_executor = _TierAwareMockExecutor(
        responses={
            ("answer_with_citations", ModelTier.SMALL): MockResponseSpec(
                output_text=bad_qa_unsupported_number,
            ),
            ("answer_with_citations", ModelTier.LARGE): MockResponseSpec(
                output_text=bad_qa_unsupported_number,
            ),
        }
    )
    fail_state, fail_summary = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="d-w2-esc-both-fail",
        query=query,
        config=config,
        llm_executor=fail_executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
    )
    assert fail_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert fail_state.total_escalations == 1
    assert [req.model.tier for req in fail_executor.call_history] == [
        ModelTier.SMALL,
        ModelTier.LARGE,
    ]
    qa_rec = fail_state.step_states["answer_with_citations"]
    assert qa_rec.state == StepLifecycleState.FAILED
    assert len(qa_rec.attempts) == 2
    assert qa_rec.final_output is None
    assert len(fail_summary["validation_failures"]) == 2


def test_strategy_d_never_escalates_refuse_abstain_or_infra_failures() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    query = "Calculate medical condonation makeup lab fee for 2 missed laboratories."

    # 1. Policy denial at gateway -> REFUSE, 0 steps, 0 escalations.
    refuse_mock = _TierAwareMockExecutor(responses={})
    refuse_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-refuse",
        query=query,
        config=config,
        llm_executor=refuse_mock,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
        policy_allowed=False,
        refusal_reason="Denied by policy gate.",
    )
    assert refuse_state.terminal_outcome == TaskTerminalOutcome.REFUSE
    assert refuse_state.total_escalations == 0
    assert len(refuse_mock.call_history) == 0

    # 2. Missing evidence in retrieval -> ABSTAIN, 0 LLM calls, 0 escalations.
    abstain_ret_mock = _TierAwareMockExecutor(responses={})
    abstain_ret_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W2,
        run_id="d-abstain-ret",
        query="Deep ocean hydrothermal vent pressure calibration",
        config=config,
        llm_executor=abstain_ret_mock,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
    )
    assert abstain_ret_state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert abstain_ret_state.total_escalations == 0
    assert len(abstain_ret_mock.call_history) == 0

    # 3. Missing evidence reported by SMALL LLM -> ABSTAIN, never escalate to invent facts.
    abstain_llm_mock = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(
                output_text=json.dumps(
                    {
                        "abstain": True,
                        "reason": "Evidence incomplete for medical condonation fee.",
                    }
                )
            ),
            ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                output_text=_w1_extract_valid()
            ),
        }
    )
    abstain_llm_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-abstain-llm",
        query=query,
        config=config,
        llm_executor=abstain_llm_mock,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
    )
    assert abstain_llm_state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert abstain_llm_state.total_escalations == 0
    assert [req.model.tier for req in abstain_llm_mock.call_history] == [ModelTier.SMALL]

    # 4. Infrastructure errors (TIMEOUT / RESOURCE_GUARD_ABORT) -> never escalate.
    for err_scenario, expected_kind in [
        (MockScenario.TIMEOUT, ExecutionErrorKind.TIMEOUT),
        (MockScenario.MODEL_UNAVAILABLE, ExecutionErrorKind.MODEL_UNAVAILABLE),
    ]:
        infra_mock = _TierAwareMockExecutor(
            responses={
                ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(
                    scenario=err_scenario,
                    error_message=f"simulated {err_scenario.value}",
                ),
                ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                    output_text=_w1_extract_valid()
                ),
            }
        )
        infra_state, _ = execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id=f"d-infra-{err_scenario.value}",
            query=query,
            config=config,
            llm_executor=infra_mock,
            retriever=retriever,
            routing_strategy=RoutingStrategyId.D,
        )
        assert infra_state.terminal_outcome == TaskTerminalOutcome.FAILED
        assert infra_state.total_escalations == 0
        assert [req.model.tier for req in infra_mock.call_history] == [ModelTier.SMALL]
        err = infra_state.step_states["extract_thresholds"].attempts[0].error
        assert err is not None and err.kind == expected_kind

    # 5. HASH_MISMATCH integrity failure must never escalate to LARGE.
    hash_bad_payload = json.loads(_w1_extract_valid())
    hash_bad_payload["evidence_hashes"] = {"w1_attendance_policy_v1#w1_att_p1": "0" * 64}
    hash_mock = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(
                output_text=json.dumps(hash_bad_payload)
            ),
            ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                output_text=_w1_extract_valid()
            ),
        }
    )
    hash_state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-hash-mismatch",
        query=query,
        config=config,
        llm_executor=hash_mock,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
    )
    assert hash_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert hash_state.total_escalations == 0
    assert [req.model.tier for req in hash_mock.call_history] == [ModelTier.SMALL]
    assert "hash_mismatch" in (hash_state.terminal_reason or "")


def test_strategy_d_respects_resource_guard_on_escalation_target() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    guard = ResourceGuard(
        ram_provider=_FixedRamProvider(avail_bytes=6 * 1024**3),
        vram_provider=_FixedVramProvider(free_mib=1_800),
    )

    class _TightGuardExecutor:
        def __init__(self) -> None:
            self.calls: list[InferenceRequest] = []

        def execute(self, request: InferenceRequest) -> InferenceResult:
            self.calls.append(request)
            mock = MockExecutor(
                default_spec=MockResponseSpec(output_text=f"```json\n{_w1_extract_valid()}\n```")
            )
            residency = mock.observe_residency(request.model)
            decision = guard.check_before_inference(
                request,
                residency,
                regime=ResidencyRegime.SIMULTANEOUS,
                other_approved_tag=VERIFIED_SMALL_MODEL.tag,
            )
            if not decision.allowed:
                assert decision.reason == ResourceDecisionReason.INSUFFICIENT_GPU_VRAM
                return InferenceResult(
                    request_id=request.request_id,
                    step_id=request.step_id,
                    status=ExecutionStatus.FAILED,
                    model_tag=request.model.tag,
                    expected_digest=request.model.digest,
                    is_simulated=True,
                    residency_before=residency,
                    residency_after=residency,
                    telemetry=TimingAndTokenTelemetry(
                        source=TelemetrySource.SIMULATED,
                        client_wall_ns=0,
                    ),
                    error=ExecutionError(
                        kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                        message=decision.message,
                        retryable=False,
                    ),
                )
            return mock.execute(request)

    guarded_exec = _TightGuardExecutor()
    state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-guard-esc-deny",
        query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        config=config,
        llm_executor=guarded_exec,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
    )
    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert state.total_escalations == 1
    assert [c.model.tier for c in guarded_exec.calls] == [ModelTier.SMALL, ModelTier.LARGE]
    att2 = state.step_states["extract_thresholds"].attempts[1]
    assert att2.error is not None
    assert att2.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT


def test_strategy_d_cumulative_budgets_escalation_caps_and_parity_with_a_b_c() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    query = "Calculate medical condonation makeup lab fee for 2 missed laboratories."

    # 1. max_escalations=0 blocks escalation cleanly on SMALL validation failure.
    zero_esc_exec = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(output_text='{"bad": 1}'),
            ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                output_text=_w1_extract_valid()
            ),
        }
    )
    s0, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-esc-cap-0",
        query=query,
        config=config,
        llm_executor=zero_esc_exec,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
        max_escalations=0,
    )
    assert s0.terminal_outcome == TaskTerminalOutcome.FAILED
    assert s0.total_escalations == 0
    assert len(zero_esc_exec.call_history) == 1
    assert "Escalation budget exhausted" in (s0.terminal_reason or "")

    # 2. max_escalations=1 permits 1 escalation then stops 2nd escalation on draft_letter.
    one_esc_exec = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(output_text='{"bad": 1}'),
            ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                output_text=_w1_extract_valid()
            ),
            ("draft_letter", ModelTier.SMALL): MockResponseSpec(output_text='{"bad": 2}'),
            ("draft_letter", ModelTier.LARGE): MockResponseSpec(output_text=_w1_draft_valid()),
        }
    )
    s1, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-esc-cap-1",
        query=query,
        config=config,
        llm_executor=one_esc_exec,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
        max_escalations=1,
    )
    assert s1.terminal_outcome == TaskTerminalOutcome.FAILED
    assert s1.total_escalations == 1
    assert [c.model.tier for c in one_esc_exec.call_history] == [
        ModelTier.SMALL,
        ModelTier.LARGE,
        ModelTier.SMALL,
    ]
    assert "Escalation budget exhausted" in (s1.terminal_reason or "")

    # 3. Tight max_total_attempts=5 on W1 blocks escalation leaving < 1 attempt/remaining step.
    tight_att_exec = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(output_text='{"bad": 1}'),
            ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                output_text=_w1_extract_valid()
            ),
        }
    )
    sa, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="d-att-cap-5",
        query=query,
        config=config,
        llm_executor=tight_att_exec,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
        max_total_attempts=5,
    )
    assert sa.terminal_outcome == TaskTerminalOutcome.FAILED
    assert sa.total_escalations == 0
    assert [c.model.tier for c in tight_att_exec.call_history] == [ModelTier.SMALL]
    assert "attempt budget" in (sa.terminal_reason or "").lower()

    # 4. Identical prompts, plan_hash, and generation settings across A, B, C, and D.
    prompts: dict[RoutingStrategyId, list[InferenceRequest]] = {}
    plan_hashes: set[str] = set()
    for strat in (
        RoutingStrategyId.A,
        RoutingStrategyId.B,
        RoutingStrategyId.C,
        RoutingStrategyId.D,
    ):
        mock_all = _TierAwareMockExecutor(
            responses={
                ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(
                    output_text=_w1_extract_valid()
                ),
                ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                    output_text=_w1_extract_valid()
                ),
                ("draft_letter", ModelTier.SMALL): MockResponseSpec(output_text=_w1_draft_valid()),
                ("draft_letter", ModelTier.LARGE): MockResponseSpec(output_text=_w1_draft_valid()),
            }
        )
        st, _ = execute_workflow(
            workflow_kind=WorkflowKind.W1,
            run_id="parity-abcd",
            query=query,
            config=config,
            llm_executor=mock_all,
            retriever=retriever,
            routing_strategy=strat,
        )
        assert st.terminal_outcome == TaskTerminalOutcome.ANSWER
        plan_hashes.add(st.plan_hash)
        prompts[strat] = mock_all.call_history

    assert len(plan_hashes) == 1
    for idx in range(2):
        ref = prompts[RoutingStrategyId.A][idx]
        for other in (RoutingStrategyId.B, RoutingStrategyId.C, RoutingStrategyId.D):
            assert prompts[other][idx].prompt == ref.prompt
            assert prompts[other][idx].config == ref.config

    # 5. CLI --strategy D + CascadeRouter bounds + tampered state rejection.
    out_d = io.StringIO()
    rc = cli_main(
        [
            "run",
            "--workflow",
            "W1",
            "--strategy",
            "D",
            "--max-escalations",
            "2",
            "--mock",
            "--query",
            query,
            "--expected-amount",
            "55.00",
        ],
        stdout=out_d,
    )
    assert rc == 0
    cli_payload = json.loads(out_d.getvalue())
    assert cli_payload["routing_strategy"] == "D"
    assert cli_payload["terminal_outcome"] == "ANSWER"
    assert cli_payload["total_escalations"] == 0

    with pytest.raises(ValueError, match="max_escalations"):
        CascadeRouter(max_escalations=99)
    with pytest.raises(ValueError, match="cannot accept max_escalations"):
        build_router(RoutingStrategyId.C, max_escalations=1)

    tampered = json.loads(ok_state_for_tamper := ok_state_fixture(config, retriever, query))
    assert ok_state_for_tamper
    tampered["total_escalations"] = 0
    with pytest.raises(ValidationError, match="total_escalations"):
        WorkflowExecutionState.model_validate(tampered)


def ok_state_fixture(
    config: object,
    retriever: DeterministicBM25Retriever,
    query: str,
) -> str:
    cfg = build_p1a_single_residency_config()
    executor = _TierAwareMockExecutor(
        responses={
            ("extract_thresholds", ModelTier.SMALL): MockResponseSpec(output_text='{"bad": 1}'),
            ("extract_thresholds", ModelTier.LARGE): MockResponseSpec(
                output_text=_w1_extract_valid()
            ),
            ("draft_letter", ModelTier.SMALL): MockResponseSpec(output_text=_w1_draft_valid()),
        }
    )
    state, _ = execute_workflow(
        workflow_kind=WorkflowKind.W1,
        run_id="tamper-fixture",
        query=query,
        config=cfg,
        llm_executor=executor,
        retriever=retriever,
        routing_strategy=RoutingStrategyId.D,
    )
    return state.model_dump_json()
