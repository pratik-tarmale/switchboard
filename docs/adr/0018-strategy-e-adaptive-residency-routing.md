# ADR-0018: Strategy E adaptive residency-aware step-level routing

**Status:** Uncommitted for review (Stage 4B)
**Date:** 2026-12-07 (IST)
**Base:** `5fbdabc` (Stage 4A)

## Context

Switchboard v3 Sections 3 and 5 define Strategy `E` as adaptive step-level model selection using current residency, step complexity, context size, remaining execution budget, and calibrated model performance under the shared Stage 4A cost model (`router/features.py`, `router/cost_model.py`).

## Decision

Implement `RoutingStrategyId.E` (`AdaptiveStepRouter`) reusing `AdaptiveCostModel` and the existing sequential runtime, executors, prompt builder, retrieval layer, and strict validators.

### Architecture & Interface Reuse

1. **Shared Step Feature Extraction (`router/features.py`):**
   - `DEFAULT_SCHEMA_FIELD_COUNTS` and `schema_field_count_for_step(StepKind)` map supported LLM steps (`LLM_EXTRACT: 2`, `LLM_DRAFT: 3`, `LLM_QA: 3`, `LLM_SUMMARY: 3`).
   - `extract_step_routing_features(...)` adapts an extended `RoutingContext` directly into bounded, label-blind `RoutingFeatures` with strict `RoutingBudget` propagation (reserving downstream attempts and latency).
   - Shared `estimate_tokens` helper (`runtime/_tokens.py`) avoids duplicating prompt token estimation between `ContextPacker` and runtime state-machine step preparation.

2. **Residency Observation (`router/strategies.py`):**
   - `observe_approved_residency(executor, config)` queries read-only `executor.observe_residency(...)` without triggering model loads or mutations.
   - `ResidencyStatus.UNKNOWN`, exceptions, or multi-model observations under `P1-A` (`SINGLE_MODEL`) degrade conservatively to `(None, False, probe_ns)`, instructing `AdaptiveCostModel` to apply cold/switch + dual resource-check penalties rather than assuming warm residency.

3. **Adaptive Step Selection & Conservative Halts (`AdaptiveStepRouter`):**
   - On Attempt 1, `AdaptiveStepRouter.evaluate_step` evaluates both `SMALL` and `LARGE` via `AdaptiveCostModel.select(features)`, returning the lowest expected-latency tier whose quality Wilson lower bound (`>= 0.8`) and full-path budget check pass.
   - If `selected_tier is None`:
     - Missing/insufficient quality calibration (`not any(quality_eligible)`) halts conservatively with `TaskTerminalOutcome.ABSTAIN`.
     - Exhausted latency/attempt budgets or missing timing calibration halts with `TaskTerminalOutcome.FAILED`.
   - In both halt paths, zero LLM inference calls are executed; Attempt 1 preserves `cost_summary` (`selected_tier=None`), `model_tag=None`, and `routing_decision=None`.

4. **Bounded Cascade Escalation (`SMALL -> LARGE`):**
   - When Attempt 1 selected `SMALL` and fails with an approved validation category in `ESCALATION_ELIGIBLE_CATEGORIES`, the runtime transitions `ESCALATION_PENDING -> READY`.
   - On Attempt 2, `AdaptiveStepRouter.evaluate_step` re-evaluates `LARGE` against live remaining latency, attempt, and escalation budgets (`escalation_allowed=False`) via `AdaptiveCostModel.estimate`. If `LARGE` exceeds remaining budget, Attempt 2 halts cleanly as `FAILED` before calling the executor.
   - Policy denials (`REFUSE`), empty-evidence abstentions (`ABSTAIN`), infrastructure/guard errors (`TIMEOUT`, `RESOURCE_GUARD_ABORT`), deterministic tool steps, and `max_escalations=0` never escalate.

5. **CLI & Telemetry Visibility:**
   - Added `--strategy E`, `--max-latency-ms`, and `--calibration-json` to `switchboard.cli`. `--calibration-json` is rejected unless `--strategy E` is active.
   - `StepAttemptRecord.cost_summary`, `collect_step_telemetry()["cost_selection"]`, and `summarize_workflow_run()["cost_selections"]` preserve full `CostSelection` breakdowns for auditing.

## Boundaries & Deferred Scope

- Strategy `F` (request-level adaptive routing), learned routers, SQLite checkpointing, and held-out benchmark runs remain unimplemented and out of scope for Stage 4B.
- Prompt construction, retrieval, validators, generation configs, and `ResourceGuard` checks remain identical across Strategies `A–E`.
