# ADR-0002: Typed Inference Contracts

**Status:** Accepted (Stage 1A)  
**Date:** 2026-12-04

## Context
Later stages (routing, state machine, SQLite checkpoints, and replay trace generation) exchange request parameters, pinned model identities, residency observations, and execution telemetry across real and mocked backends. Untyped dicts risk silent drift (e.g., digest mismatches, invalid `num_ctx`, missing telemetry coerced to `0`, or conflating HTTP success with task correctness).

## Decision
Define immutable (`frozen=True, extra="forbid"`) Pydantic v2 contracts in `src/switchboard/contracts.py`:
- `ModelIdentity` pins exact Ollama tags, 64-char SHA-256 digests, quantization, and `max_context_length`.
- `InferenceConfig` enforces finite bounds (`num_ctx`, `num_predict`, `temperature`, `timeout_s`, `keep_alive`).
- `ExecutionStatus` (`succeeded` / `failed`) and `ExecutionError` represent infrastructure outcomes only, strictly separated from `TaskTerminalOutcome` (`ANSWER` / `ABSTAIN` / `REFUSE` / `FAILED`) and `task_validated=False`.
- `ResidencyObservation` enforces a three-state `ResidencyStatus` (`resident`, `not_resident`, `unknown`) so unknown `/api/ps` state is never confused with confirmed cold non-residency.

## Consequences
- Invalid configurations, digest mismatches, and inconsistent result states fail fast at construction time.
- Generated malformed text (e.g., broken JSON from an LLM) stays `ExecutionStatus.SUCCEEDED` so downstream retry/escalation validators handle it cleanly without masking transport errors.
