# Stage 6D.2 persistent execution handover

Read actual state, never rely on conversation history. Before tagging all
methodology/technical gates must pass. The immutable base is base_runs.jsonl,
SHA-256 49ed77836ab66f148341af5f400792860753f0065cabaa558646523c9ebdfa3b.
Full plan 6480 = base 2592 + no-escalation 864 + joint ablations 1296 + retention
1728. The latter 3888 remain future-only until base review and separate approval.

After publication, HEAD must equal annotated bench-v1 and all frozen hashes must
verify. Never move/recreate bench-v1 after execution starts. Supervisor source
must match the tag; an independent full-panel audit gates input activation.

From C:\switchboard with the exact frozen environment/local server:

```powershell
$env:UV_CACHE_DIR = 'C:\switchboard\.uv-cache'
uv run python scripts/run_stage6d.py --status
uv run python scripts/run_stage6d.py
# ONLY after confirming prior supervisor/child exited: seal uncertain starts,
# preserve partial calls, and continue UNSTARTED cells, never replay started IDs.
uv run python scripts/run_stage6d.py --recover-interrupted
```

The supervisor completes at most 72 new cells per child (12 complete base blocks),
36 successful full-size batches. It never automatically retries a failed child.
It uses OS leases, fsynced events, SQLite WAL/FULL, atomic final records and
portable reconstruction. Corruption stops work; do not delete/recreate evidence.

Evidence: bench/results/stage6d/base records/events/checkpoints/progress.sqlite;
scoring/ independent per-run v4 verdicts; batches/attempt_NNNN launch/stdout/stderr;
versioned batch_NNNN.json counts/hashes; progress.jsonl, supervisor_events.jsonl
and resource_samples.jsonl. A launch without batch summary is preserved, and the
next attempt uses a new index. Read actual progress, not process exit/ANSWER alone.
Every expected finalized ID remains in the denominator, including failures.

Hardware safety remains cold >=1536 MiB host RAM / >=4850 MiB VRAM, and original
per-call limits. Supervision stops on warm floors <1024 MiB RAM / <256 MiB VRAM,
active hardware thermal slowdown, unreadable probes or <8 GiB free disk. Also
require twice projected remaining output size; the prior full-matrix projection
is below the 8 GiB reserve. No invented temperature threshold or setting tuning.
Approved models are unloaded on cell cleanup; do not kill unrelated processes.
Pressure before a cell leaves it pending; pressure after start preserves failure.

Base recomputation uses --held-out --base-only. Future explicitly approved
controls use --execute-held-out --controls-after-review --output <new-directory>,
and independent scoring --held-out --controls-only. These flags use separate
progress namespaces. Do not execute them under base-only authorization. Controls
follow no-escalation, joint ablations, retention order; every comparison is paired
within panel/task/regime/repetition with cold initial models and unchanged budgets.
No E/F reference can be pooled with primary base. References are predeclared
observations with panel-specific IDs, never outcome-dependent retries.

After each batch verify raw identities/hashes, cold cleanup, resource conditions,
exact completed/remaining counts and frozen source. Human review remains separate;
distribute only blinded public review files. Zero annotations means undefined
agreement; strict UNRESOLVED remains zero. Leave actual held-out evidence/report
updates uncommitted for review. All interruption and failure outcomes are retained.

Future control inference must also execute at the unchanged bench-v1 HEAD. If
results/documentation commits advance master after base review, use a separate
execution worktree at bench-v1. Never move the tag to a later results commit.
