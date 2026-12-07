# ADR-0019: Strategy F matched adaptive request-level routing

**Status:** Uncommitted for review (Stage 4C)
**Date:** 2026-12-07 (IST)
**Base:** `a97e248` (Stage 4B)

## Context

Specification Sections 1, 3, and 5 and Decision D1 define Strategy `F` as Switchboard's primary request-level adaptive baseline: aggregate the same bounded step features over a workflow request, pick **one** model tier (`SMALL` or `LARGE`) for all mandatory LLM steps, and use identical retrieval, prompts, validators, resource checks, and budgets as step-level Strategy `E`.

## Decision

Implement `RoutingStrategyId.F` (`AdaptiveRequestRouter`) reusing `AdaptiveCostModel.estimate_request`, `extract_step_routing_features`, `observe_approved_residency`, and the sequential runtime.

### Upfront Request Evaluation & Warm Reuse

1. **Single Causal Entry Evaluation (`state_machine.py`, `strategies.py`):**
   - Gateway policy checks and deterministic retrieval (`retrieve_policy` / `retrieve_passages`) execute identically across `A–F` (`0` LLM calls on policy denial or empty retrieval).
   - Right before the workflow's first LLM step, Strategy `F` observes approved residency once via `observe_approved_residency(...)`, constructs `RoutingContext` + `RoutingFeatures` for every mandatory LLM step in topological order, and runs `AdaptiveCostModel.estimate_request(features, tier)` for both `SMALL` and `LARGE`.
   - `probe_ns` and initial `evaluate_request` timing are charged once on the first LLM step's `RoutingDecision.routing_wall_ns`; subsequent LLM steps record reuse `RoutingDecision` entries (`strategy_f_request_reuse_<tier>`) without re-probing residency or duplicating `cost_selections`.

2. **No Double-Counting of Loading or Attempts:**
   - Within `AdaptiveCostModel.estimate_request`, Step 1 pays initial load/switch overhead (`cold_load_ms` or `switch_load_ms + unload_ms + 2 * resource_check_ms` if cold/switching/unknown, or `warm_load_ms` if already resident). Downstream LLM steps see propagated residency `(tier,)` under `SINGLE_MODEL` (or `(..., tier)` under `SIMULTANEOUS`) and pay only `warm_load_ms` (`17.13 ms` / `19.56 ms`) + `1 * resource_check_ms`.
   - When computing `RequestCostEstimate` feasibility, `state_machine.py` sets `reserved_attempts` strictly to the count of future *non-LLM* (deterministic tool) steps (`calculate_amount`, `validate_*`) because future LLM steps are already decremented inside the `estimate_request` step loop.

3. **Unavoidable Differences Between Strategy E (Step-Level) and Strategy F (Request-Level):**
   - **Routing granularity (`D1`):** Strategy `F` locks one tier (`SMALL` or `LARGE`) for all generation steps in the workflow, whereas Strategy `E` selects tiers independently per step (e.g., `SMALL` for structured extraction, `LARGE` for drafting/synthesis).
   - **Downstream prompt visibility:** At request start (before Step 1 generates text), downstream Step 2 prompts depending on Step 1's output are unknown. Strategy `F` causally passes `prompt_token_estimate=None` for downstream LLM steps (mapping to full available validated context `HARDWARE_VALIDATED_MAX_CTX - output_cap - 64`, `prompt_size_assumed=True` per ADR-0017), avoiding oracle outcome leakage, whereas Strategy `E` measures exact packed upstream prompts once Step 1 completes.
   - **Residency visibility:** Strategy `F` observes residency once upfront and assumes tier persistence across steps, whereas Strategy `E` re-observes live residency before every LLM step.
   - **Cascade escalation recovery:** Because Strategy `F` commits all generation steps to a single tier (`D1`), cross-tier `SMALL -> LARGE` escalation is disabled (`allows_cascade_escalation=False`, matching `A–C` fixed-tier execution), while policy denial (`REFUSE`), empty/missing evidence (`ABSTAIN`), integrity errors, and infrastructure failures follow identical termination rules without retries.

4. **Conservative Missing Calibration, Unknown Residency & CLI:**
   - Missing or out-of-scope quality calibration causes Strategy `F` to halt cleanly with `TaskTerminalOutcome.ABSTAIN` and `0` LLM inference calls (`cost_summary.selected_tier=None`). Budget/timing exhaustion halts with `TaskTerminalOutcome.FAILED`.
   - Unknown residency (`ResidencyStatus.UNKNOWN` or probe failure) charges worst-case initial cold/switch + dual resource-check overhead on Step 1.
   - CLI (`--strategy F`, `--max-latency-ms`, `--calibration-json`) and summary telemetry (`model_tier` resolving `"small"`, `"large"`, or `"unselected"`, plus single upfront `cost_selections`) match Strategy `E`.

## Boundaries & Deferred Scope

- Learned routing (`H4`), SQLite checkpointing/resume, live Ollama benchmarks across `E` vs `F`, and held-out benchmark runs remain unimplemented and deferred.
