# ADR-0013: Complete W2 Grounded Document Q&A and Structured Summary Pipeline

**Status:** Proposed (Stage 2E)  
**Date:** 2026-12-06

## Context
With W1 completed in Stage 2D, Stage 2E adds the second benchmark workflow template (**W2**: `retrieve_passages -> answer_with_citations -> structured_summary -> validate_summary`) from Section 4 of the Switchboard v3 specification, using the existing deterministic runtime, BM25 retriever, `ContextPacker` (`num_ctx=2048`), and `SwitchboardStepValidator`.

## Decision
1. **Unified Workflow Integration (`src/switchboard/runtime/w2_workflow.py`):**
   - `W2WorkflowRunner` wires `SequentialWorkflowRuntime` (`max_total_steps=4`, `max_total_attempts=4`), `W2ToolRunner` (`StepKind.RETRIEVAL` and `StepKind.VALIDATE`), `build_w2_prompt_builder` (`ContextPacker` reserving `256` generation + `64` template tokens, `num_predict=192`), and `SwitchboardStepValidator` synced via `step_system_prompt_provider=_w2_step_schema_instruction`.
   - Shared per-step telemetry summarization moves to `_telemetry.collect_step_telemetry` so W1 and W2 report identical token, latency, residency, and validation failure provenance.
2. **Packed-Context Scoping & Honest Support Semantics:**
   - Citations emitted in `answer_with_citations` and `structured_summary` are validated strictly against the exact passage IDs packed into that step's `ContextPacker` prompt, verifying passage hashes, required summary fields (`summary`, `key_points`, `citations`), numerical consistency against cited text/query, and non-entailment semantics (`entailment_proven=False`, `lexical_support_heuristic_only=True`).
   - Fixed `ModelTier` selection applies throughout with zero hidden retries, zero escalation, and no unauthorized tools.

## Consequences
- Both W1 and W2 run end-to-end offline and live across `SMALL` and `LARGE` fixed tiers with unified context accounting and telemetry capture in unique `bench/results/` artifacts.
- Adaptive routing (`C–F`), SQLite checkpointing/resume, and the final frozen benchmark dataset remain out of scope for Stage 2E.
