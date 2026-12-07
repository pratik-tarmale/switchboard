# ADR-0024: Stage 5C security boundaries and auditable bounded experiments

Status: implemented, uncommitted for review. Date: 2026-12-07.

## Context

Stage 5B checkpoint recovery was extended with a partially implemented Stage 5C
gateway and stress/security runner. Recovery must retain that implementation and
historical evidence. Model instructions alone cannot authorize tools or certify
citations, arithmetic, identity, resource availability or resume configuration.

## Decision

Keep the gateway enabled by default and apply it before workflow steps. Treat its
regex decisions as heuristics. Retain fixed workflow/tool authorization and
deterministic output validation as separate controls. Escape case-varied evidence
delimiters and forged section headers. Validate corpus identifiers and URI grammar,
bound JSON parsing and reject malformed Unicode with structured errors. Hash
internally composed retrieval/calculator IDs when they exceed their existing
64-character contracts, preserving the contracts and legal caller run IDs.

Resolve DB paths before deriving both process-local and OS lock identities. Keep
SQLite WAL/FULL atomicity and mismatch checks. No new assertion of authenticated
storage, exact-once inference, semantic entailment or power-loss immunity is made.

Each benchmark run has unique microsecond-qualified artifact names. Flush/fsync
each completed JSONL observation, retain local SQLite databases under ignored
`.tmp/stage5c_<run>/`, and write a unique failure artifact on an unhandled runner
exception. A nonzero result is returned if observed case expectations fail.
Retain previous runs; select an explicitly identified primary set and reject
duplicate case IDs within an execution mode during independent recomputation.

Measure Windows RSS with explicit pointer-width Win32 signatures. Include the
Python worker behind the venv launcher when sampling a CLI subprocess. Record
individual PID observations and system GPU/host-RAM samples. Label peaks as sampled
lower bounds. Do not call a post-run sample a peak, or parent memory a child leak
measurement. Preinitialize contender stores and seed an incomplete checkpoint with
a BaseException crash so SQLite schema initialization and cached terminal replay
cannot masquerade as concurrent execution recovery.

CI evidence checks compare canonical LF content against the Git blob digest.
The old manifest remains unchanged; its CRLF text representation is reconstructed
for validation on LF checkouts, while the PDF remains byte-exact. Independent Git
blob checks still verify all historical tracked evidence. Run offline gates on
both Ubuntu and Windows; do not suppress platform failures.

## Consequences

This adds modest gateway and telemetry overhead and can reject benign inputs.
No shell, dynamic code evaluator or new model is introduced. SHA-256 is corruption
detection, not a MAC. Resource checks remain conservative and platform dependent.
Raw state, selected input hashes, experiment manifests and independently computed
metrics support review; repeated diagnostic runs are not additional unique attacks.
The threat model and report explicitly retain evasion, false-positive, entailment,
replay, server-trust and finite-sampling limitations.

## Validation

Regression coverage exercises malformed Unicode values/keys, 64-character caller
IDs through retrieval and calculation, URI metadata injection, unique-case
recomputation, and the real incomplete-checkpoint contention protocol. Existing
subprocess crash, cross-process lease, rollback and budget-tampering tests remain
enabled. Full gate output and experiment paths are recorded in STAGE_5C_REPORT.md.
