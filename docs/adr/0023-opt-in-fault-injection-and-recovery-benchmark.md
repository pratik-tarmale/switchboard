# ADR-0023: Opt-In Deterministic Fault Injection and Recovery Benchmark Protocol

**Status:** Stage 5B Design & Implementation
**Date:** 2026-12-07 (IST)
**Base:** `7d8e93d` (Stage 5A)

## Context

Stage 5A (`7d8e93d`) implemented WAL-mode SQLite workflow checkpointing (`PRAGMA synchronous=FULL`), exclusive advisory + in-process run claims (`CheckpointConcurrencyError`), canonical SHA-256 state digests, and deterministic resume skipping committed `SUCCEEDED` steps and restoring `ESCALATION_PENDING` and Strategy `F` tier state.

Specification `Section 6`, `Section 8`, and `Section 13 (A7)` require verifying reliability across three canonical fault scenarios in offline CI (mocked) and locally against live Ollama:
1. **Fault 1 — Malformed JSON from model:** bounded validation failure triggers single-step `SMALL -> LARGE` escalation (`D`/`E`) without unbounded retries.
2. **Fault 2 — Abrupt process kill mid-workflow (`kill -9` / `os._exit(137)`):** subprocess resume recovers cleanly from durable SQLite without re-executing committed steps (`repeated_steps == 0`), preserving Strategy `F`'s committed tier, retry/escalation limits, and cumulative latency budgets while re-observing current model residency.
3. **Fault 3 — Model unavailable / timeout (`MODEL_UNAVAILABLE`, `TIMEOUT`):** consistent with Stage 3B/4B invariants (`ADR-0016`, `ADR-0018`), infrastructure execution errors are never escalated across model tiers and halt deterministically as `TaskTerminalOutcome.FAILED` while preserving telemetry and committed upstream steps.

## Decision

### 1. Opt-In Fault-Injection Wrapper (`src/switchboard/runtime/fault_injection.py`)

Fault injection is strictly opt-in (`FaultSpec(fault_kind=FaultKind.NONE)` is inactive; production runners and normal CLI executions carry zero fault-injection side effects):
- **`FaultKind`:**
  - `NONE`: disabled.
  - `MALFORMED_JSON`: replaces raw model output text on a single targeted `(step_id, attempt_number)` call with deterministic malformed prose/JSON, then clears so fallback/escalation attempts execute normally.
  - `MODEL_UNAVAILABLE`: returns an `InferenceResult(status=FAILED, error=ExecutionError(kind=MODEL_UNAVAILABLE, retryable=True))` on the targeted call without hitting fallback or hidden retries.
  - `TIMEOUT`: returns an `InferenceResult(status=FAILED, error=ExecutionError(kind=TIMEOUT, retryable=True))` on the targeted call.
  - `KILL_AFTER_COMMIT`: attached strictly as an opt-in `on_checkpoint_saved` hook terminating the OS subprocess (`os._exit(137)`, bypassing Python cleanup handlers just like `SIGKILL`) immediately after the target `step_id` commits atomically to SQLite.
- **`FaultInjectingExecutor`:** Wraps any `InferenceExecutor` (`MockExecutor` or live `OllamaExecutor`), forwarding `observe_residency` and `close` transparently and preserving exact underlying model identities/digests on unaffected calls.
- **CLI exposure (`cli.py`):** Exposes `--fault-inject`, `--fault-step`, and `--fault-attempt` solely when explicitly requested (invalid combinations reject at argument parse time).

### 2. Matched Recovery Evaluation Protocol (`bench/runner/run_stage5b_fault_experiments.py`)

We compare, on matched `switchboard_dev_v1` `W1` & `W2` workflows (`top_k=2`):
- **Offline Matrix:** Fault 1 (`D`/`E`), Fault 2 actual CLI subprocess interruption (`kill_after_step` + external process termination + `--resume` across `B`, `E`, `F`), Fault 3 (`MODEL_UNAVAILABLE` & `TIMEOUT`), plus side-by-side **uninterrupted (no checkpoint)**, **uninterrupted (with checkpoint)**, **restart-from-scratch**, and **checkpoint-resume**, concurrent resume conflict rejection (`CheckpointConcurrencyError`), and retry-budget bypass rejection (`CheckpointMismatchError`).
- **Live Ollama Smoke Matrix:** Paired live runs against pinned `qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:7b-instruct-q4_K_M`:
  1. Uninterrupted baseline without checkpoint vs with checkpoint (quantifying SQLite checkpoint overhead).
  2. Live Fault 2 subprocess kill (`os._exit(137)`) + `--resume` on `W1` (`E`) and `W2` (`F`) vs restart-from-scratch, checking avoided LLM calls/tokens, `repeated_steps == 0`, Strategy `F` tier preservation, residency re-observation, and output equivalence vs uninterrupted execution.
  3. Live Fault 1 (`malformed_json` forcing `SMALL -> LARGE` escalation on `E`) and Fault 3 (`model_unavailable`, `timeout` verifying deterministic `FAILED` without forbidden escalation).

## Non-Claims & Boundaries

- Fault experiments execute strictly on `switchboard_dev_v1` dev tasks; held-out `bench-v1` remains untouched.
- As established in `ADR-0022`, recovery guarantees **zero duplicate commits** of committed steps and **at-least-once re-execution for uncommitted in-flight steps** crashed prior to post-step SQLite commit (no unsupported exactly-once claim).
