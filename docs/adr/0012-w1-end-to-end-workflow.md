# ADR-0012: Complete W1 Policy Workflow Integration and Trusted Rule Derivation

**Status:** Proposed (Stage 2D)  
**Date:** 2026-12-06

## Context
Stages 2A–2C delivered the deterministic sequential state machine (`SequentialWorkflowRuntime`), read-only BM25 retrieval (`RetrievalToolRunner`), deterministic `Decimal` calculation (`safe_calculate`), bounded context packing (`ContextPacker` for `num_ctx=2048`), and separated validation (`SwitchboardStepValidator`). Integrating the complete **W1 Policy calculation + letter** pipeline requires ensuring that permitted arithmetic operations come from trusted workflow rules rather than arbitrary model instructions while strictly isolating untrusted evidence/model text.

## Decision
1. **Trusted Policy Calculation Rule Registry (`src/switchboard/runtime/w1_workflow.py`):**
   - `derive_trusted_w1_calculation(...)` derives permitted `CalculatorRequest` steps (`MULTIPLY`, `ADD`, `MIN` cap for `attendance_policy`; `PERCENTAGE_OF`, `SUBTRACT`, `MAX` zero-floor for `tuition_refund`, all at `RoundingMode.HALF_UP`, `2` decimal places) deterministically from the verified retrieved `doc_family` and validated `extracted_parameters`.
   - `W1ToolRunner` executes `calculate_amount` only when `trusted_rule_id` and its derived `CalculatorRequest` are present, and `SwitchboardStepValidator` rejects any model-supplied calculator operations that deviate from the trusted rule (`ARITHMETIC_MISMATCH`).
2. **Fixed-Model Bounded Pipeline (`W1WorkflowRunner`):**
   - Wires `SequentialWorkflowRuntime` (`max_total_steps=5`, `max_total_attempts=5`), `W1ToolRunner` (`RETRIEVAL`, `CALCULATOR`, `VALIDATE`), `build_w1_prompt_builder` (`ContextPacker` at `num_ctx=2048`, `256` generation reserve, `64` template reserve, `num_predict=192`), and `SwitchboardStepValidator`.
   - Enforces fixed `ModelTier` (`SMALL` or `LARGE`) per run with zero hidden retries or escalation, preserving per-step latency, token counts, citations, and structured terminal outcomes (`ANSWER`, `ABSTAIN`, `REFUSE`, `FAILED`).

## Consequences
- W1 runs identically across mock (`MockExecutor`) and local live (`OllamaExecutor`) inference paths while preventing prompt-injected documents or hallucinated model formulas from altering calculator execution.
- Live failures (such as JSON formatting violations, role mismatches, or missing evidence) terminate transparently with structured failure reasons and telemetry preserved in timestamped `bench/results/` artifacts.
- W2 end-to-end execution, adaptive routing strategies (`C–F`), SQLite checkpointing, and the final frozen benchmark dataset remain out of scope for Stage 2D.
