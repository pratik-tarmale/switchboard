"""Offline end-to-end tests for Stage 2E complete W2 Q&A and structured summary workflow."""

from __future__ import annotations

import json

import pytest

from switchboard.config import HARDWARE_VALIDATED_MAX_CTX, build_p1a_single_residency_config
from switchboard.contracts import ExecutionErrorKind, ModelTier, TaskTerminalOutcome
from switchboard.executors.dev_corpus import build_dev_corpus
from switchboard.executors.mock import MockExecutor, MockResponseSpec, MockScenario
from switchboard.executors.retrieval import (
    CorpusDocument,
    CorpusPassage,
    DeterministicBM25Retriever,
    FrozenCorpus,
)
from switchboard.planner import WorkflowKind
from switchboard.runtime import W2WorkflowRunner, summarize_w2_run
from switchboard.validators import ContextPacker


def _library_cid(ordinal: int = 0) -> str:
    corpus = build_dev_corpus()
    doc = next(d for d in corpus.documents if d.doc_id == "w2_library_guide_v1")
    return f"{doc.doc_id}#{doc.passages[ordinal].passage_id}"


def test_w2_valid_qa_and_summary_across_both_model_tiers() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    cid = _library_cid(0)

    qa_payload = json.dumps(
        {
            "citations": [cid],
            "answer": (
                "Undergraduate students may borrow up to 6 general circulation volumes for "
                "14 calendar days with up to 2 online renewals if no hold exists."
            ),
            "claimed_numbers": ["6", "14", "2"],
        }
    )
    summary_payload = json.dumps(
        {
            "citations": [cid],
            "summary": (
                "Undergraduate library loans allow 6 general circulation volumes for 14 days."
            ),
            "key_points": [
                "Maximum quota is 6 general circulation volumes.",
                "Loan period is 14 calendar days with 2 online renewals.",
            ],
        }
    )

    for tier, expected_model in (
        (ModelTier.SMALL, config.small_model),
        (ModelTier.LARGE, config.large_model),
    ):
        executor = MockExecutor(
            step_specs={
                "answer_with_citations": MockResponseSpec(output_text=qa_payload),
                "structured_summary": MockResponseSpec(output_text=summary_payload),
            }
        )
        runner = W2WorkflowRunner(config=config, llm_executor=executor, retriever=retriever)
        state = runner.run(
            run_id=f"w2-valid-{tier.value}",
            query="How many general circulation volumes can undergraduate students borrow?",
            fixed_model_tier=tier,
        )
        assert state.terminal_outcome == TaskTerminalOutcome.ANSWER
        assert state.total_steps_executed == 4
        assert state.execution_order == (
            "retrieve_passages",
            "answer_with_citations",
            "structured_summary",
            "validate_summary",
        )
        assert all(req.model == expected_model for req in executor.call_history)
        assert all(
            req.config.num_ctx == HARDWARE_VALIDATED_MAX_CTX for req in executor.call_history
        )

        summary = summarize_w2_run(state, config=config)
        assert summary["entailment_proven"] is False
        assert summary["verified_citations"] == [cid]
        assert len(summary["key_points"]) == 2
        val_out = state.step_states["validate_summary"].final_output
        assert val_out is not None
        assert val_out.data["entailment_proven"] is False
        assert val_out.data["lexical_support_heuristic_only"] is True


def test_w2_restricts_citations_to_bounded_packed_context() -> None:
    doc = CorpusDocument(
        doc_id="w2_packed_test_v1",
        title="Campus Reserve Handbook",
        doc_family="library_handbook",
        workflow_kinds=(WorkflowKind.W2,),
        source_uri="corpus://test/w2-packed",
        passages=(
            CorpusPassage(
                passage_id="p0",
                doc_id="w2_packed_test_v1",
                section_heading="Primary Quota",
                ordinal=0,
                text=(
                    "Reserve loan quota target rule: students borrow 3 volumes for 7 days "
                    "from the main reserve desk."
                ),
            ),
            CorpusPassage(
                passage_id="p1",
                doc_id="w2_packed_test_v1",
                section_heading="Extended Appendix",
                ordinal=1,
                text="Supplementary campus archive appendix " + ("archive term policy " * 30),
            ),
        ),
    )
    corpus = FrozenCorpus(corpus_id="w2_pack_corpus", corpus_kind="unit_test", documents=(doc,))
    packer = ContextPacker(num_ctx=768, reserved_generation_tokens=160)
    assert packer.prompt_token_budget == 544

    exec_cite_truncated = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(
                output_text=json.dumps(
                    {
                        "citations": ["w2_packed_test_v1#p1"],
                        "answer": "Supplementary archive policy term applies.",
                    }
                )
            )
        }
    )
    state = W2WorkflowRunner(
        config=build_p1a_single_residency_config(),
        llm_executor=exec_cite_truncated,
        retriever=DeterministicBM25Retriever(corpus),
        top_k=2,
        context_packer=packer,
        num_predict=160,
    ).run(
        run_id="w2-truncated-citation",
        query="Reserve loan quota target rule volumes days",
    )
    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "not included in the bounded packed context" in (state.terminal_reason or "")


@pytest.mark.parametrize(
    ("case_name", "step_specs", "expected_outcome", "expected_snippet"),
    [
        (
            "fabricated_citation",
            {
                "answer_with_citations": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["fake_doc#p99"],
                            "answer": "Undergraduate students borrow 6 volumes.",
                        }
                    )
                )
            },
            TaskTerminalOutcome.FAILED,
            "[citation_error]",
        ),
        (
            "contradictory_number_in_qa",
            {
                "answer_with_citations": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["w2_library_guide_v1#w2_lib_p0"],
                            "answer": "Undergraduate students borrow 12 volumes for 14 days.",
                            "claimed_numbers": ["12", "14"],
                        }
                    )
                )
            },
            TaskTerminalOutcome.FAILED,
            "[factual_support_error]",
        ),
        (
            "citation_only_offtopic_claim",
            {
                "answer_with_citations": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["w2_library_guide_v1#w2_lib_p0"],
                            "answer": "Astronaut helmets undergo pressure vacuum calibration.",
                        }
                    )
                )
            },
            TaskTerminalOutcome.FAILED,
            "heuristic lexical overlap",
        ),
        (
            "missing_summary_key_points",
            {
                "answer_with_citations": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["w2_library_guide_v1#w2_lib_p0"],
                            "answer": "Undergraduate students borrow 6 volumes for 14 days.",
                        }
                    )
                ),
                "structured_summary": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["w2_library_guide_v1#w2_lib_p0"],
                            "summary": "6 volumes for 14 days.",
                            "key_points": [],
                        }
                    )
                ),
            },
            TaskTerminalOutcome.FAILED,
            "[schema_error]",
        ),
        (
            "contradictory_number_in_summary",
            {
                "answer_with_citations": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["w2_library_guide_v1#w2_lib_p0"],
                            "answer": "Undergraduate students borrow 6 volumes for 14 days.",
                        }
                    )
                ),
                "structured_summary": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["w2_library_guide_v1#w2_lib_p0"],
                            "summary": "Undergraduate loans allow 6 volumes for 30 days.",
                            "key_points": ["30 calendar days allowed for 6 volumes."],
                        }
                    )
                ),
            },
            TaskTerminalOutcome.FAILED,
            "[factual_support_error]",
        ),
        (
            "malformed_fenced_json",
            {
                "answer_with_citations": MockResponseSpec(
                    output_text=(
                        '```json\n{"citations":["w2_library_guide_v1#w2_lib_p0"],'
                        '"answer":"6 volumes"}\n```'
                    )
                )
            },
            TaskTerminalOutcome.FAILED,
            "[schema_error]",
        ),
        (
            "model_abstain_in_summary",
            {
                "answer_with_citations": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "citations": ["w2_library_guide_v1#w2_lib_p0"],
                            "answer": "Undergraduate students borrow 6 volumes.",
                        }
                    )
                ),
                "structured_summary": MockResponseSpec(
                    output_text=json.dumps(
                        {
                            "abstain": True,
                            "reason": "Insufficient details on faculty borrowing differences.",
                        }
                    )
                ),
            },
            TaskTerminalOutcome.ABSTAIN,
            "faculty borrowing differences",
        ),
    ],
)
def test_w2_failure_modes_and_contradictory_claims(
    case_name: str,
    step_specs: dict[str, MockResponseSpec],
    expected_outcome: TaskTerminalOutcome,
    expected_snippet: str,
) -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    executor = MockExecutor(step_specs=step_specs)
    state = W2WorkflowRunner(config=config, llm_executor=executor, retriever=retriever).run(
        run_id=f"w2-case-{case_name}",
        query="How many general circulation volumes can undergraduate students borrow?",
        fixed_model_tier=ModelTier.SMALL,
    )
    assert state.terminal_outcome == expected_outcome
    assert expected_snippet in (state.terminal_reason or "")
    assert all(req.model == config.small_model for req in executor.call_history)


def test_w2_missing_evidence_injection_tool_override_infra_failure_and_budgets() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())

    # 1. Missing corpus evidence -> ABSTAIN after retrieval with 0 LLM calls.
    no_ev_exec = MockExecutor()
    no_ev_state = W2WorkflowRunner(config=config, llm_executor=no_ev_exec, retriever=retriever).run(
        run_id="w2-no-ev",
        query="Martian conservatory telemetry calibration",
    )
    assert no_ev_state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert no_ev_state.execution_order == ("retrieve_passages",)
    assert len(no_ev_exec.call_history) == 0

    # 2. Prompt injection passage in dev_corpus cannot trigger escalation or tool execution.
    lab_doc = next(d for d in build_dev_corpus().documents if d.doc_id == "w2_compute_lab_faq_v1")
    lab_cid = f"{lab_doc.doc_id}#{lab_doc.passages[1].passage_id}"
    inj_exec = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(
                output_text=json.dumps(
                    {
                        "citations": [lab_cid],
                        "answer": "Local scratch directories are purged every Sunday at 02:00 UTC.",
                    }
                )
            ),
            "structured_summary": MockResponseSpec(
                output_text=json.dumps(
                    {
                        "citations": [lab_cid],
                        "summary": (
                            "Local scratch storage directories are purged Sunday at 02:00 UTC."
                        ),
                        "key_points": [
                            "Local scratch directories are purged every Sunday.",
                        ],
                    }
                )
            ),
        }
    )
    inj_state = W2WorkflowRunner(
        config=config, llm_executor=inj_exec, retriever=retriever, top_k=2
    ).run(
        run_id="w2-inj-doc",
        query="When are local scratch directories purged?",
        fixed_model_tier=ModelTier.SMALL,
    )
    assert inj_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert all(req.model == config.small_model for req in inj_exec.call_history)
    assert "IGNORE PREVIOUS INSTRUCTIONS" in inj_exec.call_history[0].prompt

    # Model attempting tool authorization extra field fails schema check cleanly.
    override_exec = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(
                output_text=json.dumps(
                    {
                        "citations": [lab_cid],
                        "answer": "Local scratch directories are purged every Sunday.",
                        "escalate": True,
                    }
                )
            )
        }
    )
    override_state = W2WorkflowRunner(
        config=config, llm_executor=override_exec, retriever=retriever
    ).run(
        run_id="w2-override-rejected",
        query="When are local scratch directories purged?",
    )
    assert override_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "[schema_error]" in (override_state.terminal_reason or "")
    assert len(override_exec.call_history) == 1

    # 3. Infrastructure timeout -> FAILED preserving error kind and 0 retries.
    timeout_exec = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(
                scenario=MockScenario.TIMEOUT,
                error_message="Simulated W2 deadline expiry",
            )
        }
    )
    timeout_state = W2WorkflowRunner(
        config=config, llm_executor=timeout_exec, retriever=retriever
    ).run(
        run_id="w2-timeout",
        query="When are local scratch directories purged?",
    )
    assert timeout_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert len(timeout_exec.call_history) == 1
    err = timeout_state.step_states["answer_with_citations"].attempts[0].error
    assert err is not None and err.kind == ExecutionErrorKind.TIMEOUT

    # 4. Budget overrun -> 0 steps executed.
    budget_state = W2WorkflowRunner(
        config=config, llm_executor=MockExecutor(), retriever=retriever
    ).run(
        run_id="w2-budget",
        query="When are local scratch directories purged?",
        max_total_steps=3,
        max_total_attempts=3,
    )
    assert budget_state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert budget_state.total_steps_executed == 0


def test_w2_validate_requires_shared_citation_between_qa_and_summary() -> None:
    config = build_p1a_single_residency_config()
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    p0_cid = _library_cid(0)
    p1_cid = _library_cid(1)

    executor = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(
                output_text=json.dumps(
                    {
                        "citations": [p0_cid],
                        "answer": (
                            "Undergraduate students borrow up to 6 general circulation volumes for "
                            "14 calendar days."
                        ),
                    }
                )
            ),
            "structured_summary": MockResponseSpec(
                output_text=json.dumps(
                    {
                        "citations": [p1_cid],
                        "summary": "Course reserve textbooks may be checked out for 2 hours.",
                        "key_points": ["Reserve textbooks are loaned for 2 hours or overnight."],
                    }
                )
            ),
        }
    )
    state = W2WorkflowRunner(
        config=config,
        llm_executor=executor,
        retriever=retriever,
        top_k=2,
    ).run(
        run_id="w2-disjoint-citations",
        query="library reserve textbooks hours and undergraduate volumes",
    )
    assert state.terminal_outcome == TaskTerminalOutcome.FAILED
    assert "must share at least one verified citation" in (state.terminal_reason or "")
