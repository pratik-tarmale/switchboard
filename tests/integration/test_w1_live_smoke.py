"""Opt-in bounded live W1 workflow smoke test using both approved models."""

from __future__ import annotations

import pytest

from switchboard.config import build_p1a_single_residency_config
from switchboard.contracts import ModelTier, TaskTerminalOutcome
from switchboard.executors import OllamaExecutor, build_dev_corpus
from switchboard.executors.retrieval import DeterministicBM25Retriever
from switchboard.runtime import W1WorkflowRunner, summarize_w1_run

pytestmark = pytest.mark.live


def test_live_w1_smoke_both_approved_models() -> None:
    config = build_p1a_single_residency_config()
    executor = OllamaExecutor(config=config)
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    runner = W1WorkflowRunner(
        config=config,
        llm_executor=executor,
        retriever=retriever,
        top_k=2,
    )
    try:
        small_state = runner.run(
            run_id="live-w1-small",
            query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            fixed_model_tier=ModelTier.SMALL,
        )
        small_summary = summarize_w1_run(small_state, config=config, expected_amount="55.00")
        assert small_summary["model_tag"] == config.small_model.tag
        assert small_state.total_steps_executed >= 1
        if small_state.terminal_outcome == TaskTerminalOutcome.ANSWER:
            assert small_summary["calculated_amount"] == "55.00"
            assert small_summary["draft_final_amount"] == "55.00"
            assert small_summary["total_eval_tokens"] > 0
        else:
            # Small model (1.5B) currently tends to wrap strict JSON inside ```json fences;
            # verify no silent fence stripping occurred and failure reason is recorded.
            assert small_state.terminal_outcome == TaskTerminalOutcome.FAILED
            assert len(small_summary["validation_failures"]) >= 1

        large_state = runner.run(
            run_id="live-w1-large",
            query="Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            fixed_model_tier=ModelTier.LARGE,
        )
        large_summary = summarize_w1_run(large_state, config=config, expected_amount="55.00")
        assert large_summary["model_tag"] == config.large_model.tag
        assert large_state.terminal_outcome == TaskTerminalOutcome.ANSWER
        assert large_state.total_steps_executed == 5
        assert large_summary["calculated_amount"] == "55.00"
        assert large_summary["draft_final_amount"] == "55.00"
        assert large_summary["total_eval_tokens"] > 0
    finally:
        executor.close()
