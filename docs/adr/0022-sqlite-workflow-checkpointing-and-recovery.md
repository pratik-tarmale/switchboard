# ADR-0022: SQLite-Backed Atomic Workflow Checkpointing and Recovery

**Status:** Stage 5A Design & Implementation
**Date:** 2026-12-07 (IST)
**Base:** `80d0484` (Stage 4E)

## Context

Switchboard v3 (Specification `Section 6`, `Section 9`, `Section 11`, `Section 13 A7`, `Appendix B`, and `D10`) requires durable, WAL-mode SQLite workflow checkpoints so interrupted runs (for example, mid-workflow `kill -9`) can resume cleanly without re-executing committed steps, while preserving retry/escalation budgets, Strategy `F` request-level tier commitments, terminal outcomes, and integrity checks.

Per `D10`, at-rest payload encryption (`cryptography.fernet`) remains deferred until core benchmark completion; checkpoints store synthetic/redacted workflow inputs and validated outputs only, with strict credential-free storage invariants.

## Decision

We implement `src/switchboard/storage/sqlite.py` (`SQLiteCheckpointStore`) and integrate optional checkpointing and deterministic recovery into `SequentialWorkflowRuntime`, `SwitchboardWorkflowRunner`, `execute_workflow`, and `cli.py` (`--checkpoint-db`, `--resume`).

### 1. Schema (`switchboard.checkpoint.v1`) & Normalized Persistence

SQLite opens with `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=FULL` (configurable `"FULL"` default or `"NORMAL"`), `PRAGMA foreign_keys=ON`, and `PRAGMA busy_timeout=5000`:
- `checkpoint_schema` (`id = 1`, `schema_version = "switchboard.checkpoint.v1"`): explicit version verification before loading state.
- `workflow_runs` (`run_id` PK): durable workflow metadata (`workflow_kind`, `plan_hash`, `corpus_hash`, `small_model_digest`, `large_model_digest`, `residency_regime`, `routing_strategy`, `fixed_model_tier`, `cached_request_tier`, `pending_escalation_category`, `lifecycle_state`, `terminal_outcome`, `terminal_reason`, `prior_elapsed_ns`, `total_routing_wall_ns`, `total_escalations`, `total_attempts_used`, `step_budget`, `attempt_budget`, `escalation_budget`, `workflow_input_json`, `execution_order_json`, `state_json`, `state_sha256`, `updated_utc`).
- `workflow_steps` (`(run_id, step_id)` PK, foreign key `ON DELETE CASCADE`): `step_order`, `step_kind`, `state`, `attempt_count`, `final_output_json`.
- `workflow_step_attempts` (`(run_id, step_id, attempt_number)` PK, foreign key `ON DELETE CASCADE`): normalized attempt records (`final_state`, `executor_kind`, `model_tag`, `routing_decision_json`, `cost_summary_json`, `validator_passed`, `validator_message`, `error_json`, `duration_ns`, `attempt_json`).

### 2. Transaction Boundaries, Atomicity & Idempotency

- **Transaction boundaries:** Each `save_checkpoint(...)` executes inside one explicit `BEGIN IMMEDIATE ... COMMIT` transaction (rolling back completely on any error). Validated step outputs, attempt records, routing decisions, budget counters, cumulative elapsed nanoseconds, Strategy `F` `cached_request_tier`, and `WorkflowExecutionState` snapshot commit atomically together.
- **Commit points during runtime:**
  1. Initial `RUNNING` state before executing steps (recording committed budget/identity lock).
  2. Immediately after each completed step transition (`SUCCEEDED` or `FAILED`).
  3. Immediately after an Attempt 1 `ESCALATION_PENDING` transition (recording burned attempt + escalation budget before Attempt 2 executes).
  4. Final `COMPLETED` transition (`ANSWER`, `ABSTAIN`, `REFUSE`, or `FAILED`).
- **Idempotent checkpoint writes:** Canonical payload serialization plus `state_sha256` lets duplicate saves of an identical committed checkpoint succeed idempotently (`written=False`, zero duplicate rows). Conflicting overwrites of a previously committed step result or finalized run raise `CheckpointIntegrityError` instead of silently mutating committed history.

### 3. Strict Integrity Verification & Mismatch Rejection

On load/resume (`load_checkpoint(...)`), the store verifies before returning control to the runtime:
- **Schema compatibility (`CheckpointCompatibilityError`):** missing tables/columns or unsupported `schema_version` are rejected.
- **Tampering & corruption (`CheckpointCorruptionError`):** malformed JSON, missing normalized `workflow_steps`/`workflow_step_attempts` rows, Pydantic `WorkflowExecutionState` validation failures, or mismatching `state_sha256` cryptographic digest over the canonical envelope (covering `run_id`, identity digests/hashes, budgets, `cached_request_tier`, `prior_elapsed_ns`, normalized steps/attempts, and `state`) fail immediately without partial recovery.
- **Identity & configuration mismatch (`CheckpointMismatchError`):** mismatches in `workflow_kind`, canonical `plan_hash`, `small_model_digest`, `large_model_digest`, `corpus_hash` (when known), `residency_regime`, `routing_strategy`, `fixed_model_tier`, `query`, `policy_allowed`, or retry/escalation/latency budget bounds fail explicitly before any step executes.

### 4. Recovery Semantics, Concurrency Exclusion, Durability & Non-Exactly-Once Limits

- **Concurrent resume exclusion (`CheckpointConcurrencyError`):** Executing or resuming a checkpointed `run_id` acquires an exclusive lease (`SQLiteCheckpointStore.claim_run`) combining an in-process `(db_path, run_id)` claim set with a non-blocking OS kernel advisory lock (`msvcrt.locking` on Windows; `fcntl.flock` on POSIX). Concurrent live resumes for the same `run_id` fail immediately with zero duplicate executions, while an abrupt process kill (`kill -9`) lets the OS kernel release the lock instantaneously so recovery can proceed.
- **Process-crash vs power-loss guarantees:**
  - *Process crash (`kill -9`, `SIGINT`, unhandled exit):* `BEGIN IMMEDIATE ... COMMIT` in WAL mode ensures every committed transaction survives process death atomically; incomplete writes roll back cleanly, and committed `SUCCEEDED`/`ESCALATION_PENDING`/`COMPLETED` steps never partially commit.
  - *Power loss / OS crash:* Default `PRAGMA synchronous=FULL` (`fsync` on WAL commit frames, unlike `synchronous=NORMAL`) protects committed WAL frames at the SQLite boundary, subject strictly to underlying OS/storage controller write-barrier honesty on consumer SSD hardware (not independently testable without hardware power-cut testing).
- **Zero re-execution of committed steps:** Committed `SUCCEEDED` steps never re-run; their `final_output` reconstructs `upstream_outputs`. If `ESCALATION_PENDING` was committed after Attempt 1 (`SMALL`), Attempt 1 does not re-run; only Attempt 2 (`LARGE`) executes within the preserved attempt and escalation budgets. If the run already reached `COMPLETED`, `resume` returns the verified completed state immediately (`0` executions).
- **Residency re-observation & cumulative budget preservation:** Upon resuming an incomplete run, the runtime re-observes current Ollama model residency (`observe_approved_residency`) rather than assuming stale in-memory state from before the crash, and accounts `prior_elapsed_ns + current_epoch_ns` across repeated interruptions against `max_total_latency_ms`.
- **Strategy `F` commitment:** Strategy `F`'s selected `cached_request_tier` is persisted in SQLite on Step 1 commit and restored on resume so downstream steps stay committed to the single-tier plan.
- **Why exact-once execution is NOT claimed (Spec Appendix B):** Switchboard guarantees **zero duplicate commits** of already-committed steps and **at-least-once execution for uncommitted in-flight steps**: if the process is terminated *after* dispatching an LLM/tool call externally but *before* the post-step `COMMIT`, that in-flight attempt is absent from SQLite and will be re-executed on resume (safe because Switchboard tools are read-only / deterministic and LLM calls are side-effect free).
- **Sensitive data guard:** Checkpoints reject payloads matching embedded credential/private-key signatures before persistence.

## Consequences & Deferred Scope

- Fault-injection test harness (`kill -9`, timeout/unavailable fallback matrix across workflows) and held-out `bench-v1` runs remain deferred to Stage 5B/Stage 6.
- Optional Fernet at-rest encryption (`D10`) remains deferred cleanly behind `SQLiteCheckpointStore` serialization boundaries.
