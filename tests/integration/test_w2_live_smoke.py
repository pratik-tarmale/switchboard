"""Opt-in bounded live W2 workflow smoke test using matched tasks on both models."""

from __future__ import annotations

import pytest

from switchboard.config import build_p1a_single_residency_config
from switchboard.contracts import ModelTier, TaskTerminalOutcome
from switchboard.executors import OllamaExecutor, build_dev_corpus
from switchboard.executors.retrieval import DeterministicBM25Retriever
from switchboard.runtime import W2WorkflowRunner, summarize_w2_run

pytestmark = pytest.mark.live


def test_live_w2_smoke_matched_tasks_both_approved_models() -> None:
    config = build_p1a_single_residency_config()
    executor = OllamaExecutor(config=config)
    retriever = DeterministicBM25Retriever(build_dev_corpus())
    runner = W2WorkflowRunner(
        config=config,
        llm_executor=executor,
        retriever=retriever,
        top_k=2,
    )
    query = (
        "How many general circulation volumes can undergraduate students borrow and for how "
        "many calendar days?"
    )
    try:
        small_state = runner.run(
            run_id="live-w2-small",
            query=query,
            fixed_model_tier=ModelTier.SMALL,
        )
        small_summary = summarize_w2_run(small_state, config=config)
        assert small_summary["model_tag"] == config.small_model.tag
        assert small_state.total_steps_executed >= 1
        if small_state.terminal_outcome == TaskTerminalOutcome.ANSWER:
            assert small_state.total_steps_executed == 4
            assert len(small_summary["verified_citations"]) >= 1
            assert len(small_summary["key_points"]) >= 1
            assert small_summary["total_eval_tokens"] > 0
        else:
            assert small_state.terminal_outcome == TaskTerminalOutcome.FAILED
            assert len(small_summary["validation_failures"]) >= 1

        large_state = runner.run(
            run_id="live-w2-large",
            query=query,
            fixed_model_tier=ModelTier.LARGE,
        )
        large_summary = summarize_w2_run(large_state, config=config)
        assert large_summary["model_tag"] == config.large_model.tag
        assert large_state.terminal_outcome == TaskTerminalOutcome.ANSWER
        assert large_state.total_steps_executed == 4
        assert len(large_summary["verified_citations"]) >= 1
        assert len(large_summary["key_points"]) >= 1
        assert large_summary["entailment_proven"] is False
        assert large_summary["total_eval_tokens"] > 0
    finally:
        executor.close()
