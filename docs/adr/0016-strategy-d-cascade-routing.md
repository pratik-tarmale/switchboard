# ADR-0016: Strategy D Bounded Cascade Routing

**Status:** Proposed (Stage 3B)  
**Date:** 2026-12-06

## Context
Stage 3A committed (`d968949`) the typed routing interface (`StepRouter`, `RoutingContext`, `RoutingDecision`, `StaticRoutingRuleSet`) and fixed/static strategies `A`, `B`, and `C`. Section 5 & Section 6 of `Switchboard_v3_Build_Spec.pdf` define **Strategy D (`Cascade: small first, one escalation on validation failure`)** alongside the step lifecycle state `ESCALATION_PENDING` (`PENDING -> READY -> RUNNING -> VALIDATING -> ESCALATION_PENDING -> READY -> RUNNING -> VALIDATING -> SUCCEEDED | FAILED`). Strategies `E`, `F`, checkpointing, and the final benchmark dataset remain deferred.

## Decision
1. **Bounded Cascade Strategy (`CascadeRouter`, `src/switchboard/router/strategies.py`):**
   - `RoutingStrategyId` (`src/switchboard/contracts.py`) adds `D = "D"` while keeping `E` and `F` unimplemented.
   - Attempt 1 on any LLM step selects `ModelTier.SMALL` (`strategy_d_cascade_initial_small`).
   - Escalation (`Attempt 2 -> ModelTier.LARGE`, `strategy_d_cascade_escalate_large`) is permitted **at most once per LLM step** and **only** when ALL safety & budget invariants hold:
     - Validation failure belongs to the specification-approved categories (`ESCALATION_ELIGIBLE_CATEGORIES = {"schema_error", "citation_error", "factual_support_error", "arithmetic_mismatch"}`, surfaced explicitly via `StepValidationResult.failure_category` from `DetailedValidationReport`).
     - Policy denials (`REFUSE`), missing evidence (`ABSTAIN`), provenance integrity mismatches (`hash_mismatch`), prompt/validator runtime faults, deterministic tool steps (`RETRIEVAL`, `CALCULATOR`, `VALIDATE`), and infrastructure failures (`TIMEOUT`, `MODEL_UNAVAILABLE`, `TRANSPORT_ERROR`, `MALFORMED_API_RESPONSE`, `RESOURCE_GUARD_ABORT`) **never escalate**.
     - Cumulative escalation count (`total_escalations <= min(WorkflowInput.max_escalations, CascadeRouter.max_escalations)`) and cumulative workflow attempt budget (`total_attempts_used + 1 + remaining_steps_after <= attempt_budget`) have headroom.

2. **Strategy Parity, Failure Preservation, and Total Latency Accounting:**
   - Predefined workflow DAGs (`templates.py`) set `max_attempts=2` uniformly across LLM steps (and `1` on deterministic tools), with `WORKFLOW_PROFILES` setting `default_max_attempts=7` (`W1`) and `6` (`W2`) uniformly across `A–D` (`Spec Section 5` fairness: identical templates, retrieval, prompts, validators, `num_ctx=2048`, `response_format="json"`, and `ResourceGuard` checks; strategies `A`, `B`, `C` enforce `allows_cascade_escalation=False`).
   - Attempt 1 failures are never hidden or repaired: `StepExecutionRecord` preserves Attempt 1 (`ESCALATION_PENDING`, validator message, tokens, `RoutingDecision`), `collect_step_telemetry` sums tokens/latencies across all attempts, and `WorkflowExecutionState.total_wall_ns` / `total_escalations` include failed small attempts, routing overhead, and model-switching load times.

## Consequences
- Enables clean Strategy `D` vs `A`/`B`/`C` comparisons without hidden retries, silent repairs, or benchmark-label access.
- `WorkflowExecutionState` enforces roundtrip validation of `total_escalations == sum(ESCALATION_PENDING)`, initial `SMALL -> LARGE` escalation order, and zero multi-attempt trajectories outside Strategy `D`.
