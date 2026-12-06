# ADR-0015: Typed Routing Interface and Baseline Strategies A, B, and C

**Status:** Proposed (Stage 3A)  
**Date:** 2026-12-06

## Context
Stages 1 and 2 established bounded Ollama execution, deterministic BM25 retrieval, strict validation (`ANSWER`/`ABSTAIN`/`REFUSE`/`FAILED`), and unified `W1`/`W2` orchestration under a single fixed `ModelTier` per run. Stage 3A introduces Switchboard's routing abstraction (`src/switchboard/router/`) alongside baseline strategies **A**, **B**, and **C** from Sections 4 and 5 of `Switchboard_v3_Build_Spec.pdf`, while leaving adaptive strategies **D**, **E**, and **F**, SQLite checkpointing/resume, and the final frozen benchmark dataset for subsequent stages.

## Decision
1. **Typed Routing Contracts & Interface (`src/switchboard/router/contracts.py`, `src/switchboard/planner/contracts.py`):**
   - `RoutingStrategyId` (`A`, `B`, `C`) explicitly restricts Stage 3A to the three baseline/static strategies (`D–F` are intentionally unimplemented).
   - `RoutingContext` (`extra="forbid"`) supplies only trusted step metadata (`run_id`, `workflow_kind`, `step_id`, `step_kind`, `attempt_number`, `prompt_token_estimate`) and rejects deterministic tool step kinds (`RETRIEVAL`, `CALCULATOR`, `VALIDATE`), expected answers, benchmark labels, and raw corpus text.
   - `RoutingDecision` records `strategy_id`, `step_id`, `step_kind`, `selected_tier`, `selected_model_tag`, `rule_id`, human-readable `reason`, and separately measured integer-nanosecond `routing_wall_ns`.
   - `StepRouter` defines `strategy_id` and `select_model(context, config) -> RoutingDecision`.

2. **Strategies A, B, and C (`src/switchboard/router/strategies.py`):**
   - **Strategy A (`FixedSmallRouter`):** Unconditionally routes every LLM step to `ModelTier.SMALL` (`qwen2.5:1.5b-instruct-q4_K_M`, `rule_id="strategy_a_fixed_small"`).
   - **Strategy B (`FixedLargeRouter`):** Unconditionally routes every LLM step to `ModelTier.LARGE` (`qwen2.5:7b-instruct-q4_K_M`, `rule_id="strategy_b_fixed_large"`).
   - **Strategy C (`StaticRuleRouter`, `DEFAULT_STATIC_STEP_RULES`):** Maps each LLM `StepKind` to a deterministic tier derived directly from Specification Section 4 & Section 5:
     - `StepKind.LLM_EXTRACT` -> `SMALL` (`static_w1_extract_small`): structured JSON threshold extraction from retrieved policy clauses (proven `3/3` reliable on `1.5B` in Stage 2F with `response_format="json"`).
     - `StepKind.LLM_DRAFT` -> `LARGE` (`static_w1_draft_large`): longer multi-constraint policy determination letter drafting requiring exact arithmetic fidelity (`7B` scored `3/3` in Stage 2F where `1.5B` failed `2/3`).
     - `StepKind.LLM_QA` -> `SMALL` (`static_w2_qa_small`): grounded factual Q&A extraction from retrieved passages.
     - `StepKind.LLM_SUMMARY` -> `LARGE` (`static_w2_summary_large`): multi-passage structured schema synthesis integrating Q&A output and retrieved evidence.
   - `StaticRoutingRuleSet` enforces complete coverage of all four LLM `StepKind`s and forbids rules targeting deterministic tools.

3. **Runtime, Parity & Telemetry Integration (`state_machine.py`, `pipeline.py`, `_telemetry.py`, `cli.py`):**
   - `SequentialWorkflowRuntime`, `SwitchboardWorkflowRunner`, and `execute_workflow` consult `StepRouter` solely for LLM steps; deterministic tools (`retrieve_*`, `calculate_amount`, `validate_*`) stay unrouted (`routing_decision=None`, `model_tag=None`).
   - Retrieval, `ContextPacker` prompts (`num_ctx=2048`, `response_format="json"`, `num_predict=192`), validators, execution budgets, `ResourceGuard` checks, and strict no-retry/no-escalation semantics remain identical across Strategies A, B, and C.
   - `WorkflowExecutionState` tracks `routing_strategy`, `fixed_model_tier` (`SMALL` for A, `LARGE` for B, `None` for per-step C), and exact sum `total_routing_wall_ns`.

## Consequences
- Fair comparison parity (`A` vs `B` vs `C`) is guaranteed structurally: the only difference in LLM requests is `InferenceRequest.model`.
- Routing overhead (`routing_wall_ns` / `total_routing_wall_ms`) is measured separately from model load and inference latencies.
- CLI exposes `--strategy A|B|C` alongside mutually exclusive fixed `--tier`.
- Adaptive cascading (`D`), residency-cost routing (`E`), request-level routing (`F`), checkpointing, and the final held-out benchmark remain cleanly deferred.
