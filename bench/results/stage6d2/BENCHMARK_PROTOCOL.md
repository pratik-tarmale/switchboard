# bench-v1 execution protocol: review candidate

No held-out execution is permitted during Stage 6C. The controller defaults to
plan verification. The author must accept the preregistration, commit Stage 6C,
and create an annotated bench-v1 tag; execution must use that tagged HEAD and
matching frozen files. The controller never creates the tag. Explicit execution
without it is rejected before input activation, output writes or model access.

## Frozen matrix and configuration

`bench/configs/bench_v1/experiment.json` and `runs.jsonl` are authoritative.
72 opaque held-out task identifiers x six base strategies x two regimes = 864
base cells; three repeats yield 2,592 executions. E_noesc, E_minus_residency and
E_minus_budget each add 432; E_keepalive0/F_keepalive0 add 864. Total: 4,752.
The controller does not open held-out labels online. Static planning reads opaque
IDs and verifies bytes; queries/documents activate only after the execution gate.

Task order uses seed 20261208, variant permutation seed 20261209. All eleven
variants occur in the same task/regime/repeat block. A cyclic Latin rotation
advances one position per block; position counts differ by at most one across
432 blocks. Regime order alternates with task index+repeat. Repeat order is 0,1,2;
the model seed remains 42 across repeats, measuring timing/implementation variance
without pretending different seeds make independent tasks. Stable run IDs hash
the full configuration, split, task ID, regime, variant and repeat. No random
seed or ordering is selected from outcomes.

Primary settings: Qwen2.5 1.5B/7B instruct Q4_K_M, with digests
`65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b`
and `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`.
BM25 top_k=4; context 2048; generation cap 192; reserved generation/template
256/64 (prompt pack budget 1728); temperature 0; JSON; seed 42; per-call timeout
120 seconds; automatic GPU allocation as in the existing P1 implementation.
Model catalog digests are checked before a cell, and by the executor.

The observed host is Windows, Python 3.12.16, RTX 4060 Laptop GPU, driver 617.71,
8188 MiB VRAM. Ollama is frozen at **0.40.21**, while Stage 0 recorded 0.40.19.
Stage 0 timings and existing calibration are reused without retuning. This
version transfer adds prediction/quality uncertainty and must be reported.
P1-A permits one resident model and explicitly evicts others; P1-B permits two.
They are two residency regimes on one hardware profile.

Primary keep_alive=5m; named keep_alive=0 controls change only this condition and
charge known non-retention in both E/F cost predictions. Every cell begins cold
with approved models absent. Unload only approved models; preserve unrelated
models/processes and pause if they remain resident. Do not warm selected
strategies, rely on inherited cross-request warmth, or mix conditions in analysis.

## Budgets, escalation and ablations

W1: five steps, seven total attempts. W2: four steps, six attempts. Workflow
admission budget 120,000 ms, at most two escalations, at most one SMALL-to-LARGE
escalation on each eligible LLM step. A/B/C/F/E_noesc have zero escalations;
D/E and their named ablations retain the declared escalation behavior.
Eligible errors are schema/citation/factual-support/arithmetic. Infrastructure
errors, policy refusals and missing evidence do not get hidden retries. The
workflow budget is an admission check, not a guarantee that a call starting
before the deadline finishes within it. Actual outliers remain measured.

E_minus_residency sets only predicted load/switch terms to zero and the predicted
guard term to a constant 100 ms. Actual residency, ResourceGuard, eviction,
validation and execution costs remain active. E_minus_budget removes only
router prediction-budget/reserve constraints; unchanged hard runtime attempt,
latency, policy, context and hardware guards still apply. E_noesc sets escalation
to zero, matching F. No ablation disables execution safety or alters ground truth.

## Preflight and resource pressure

Record server/catalog identity, hardware/software, starting residency and host/GPU
snapshots. Require the frozen server version, GPU/driver identity, Python and OS.
After approved-model unloading, require >=1536 MiB available host RAM and >=4850
MiB free VRAM uniformly before starting any variant. Missing observations pause
the batch, rather than being treated as zero or selectively allowing cheap
strategies. Per-inference ResourceGuard thresholds remain the original policy,
including warm/residency/coexistence checks. If pressure arises after starting a
cell, its failure stays in the primary denominator. No sleeps/retries chosen to
rescue favorable strategies. Clear pressure externally, document the pause, and
continue only unstarted cells. Postflight records cleanup and residual residency.
Resource snapshots are sampled and cannot establish a continuous peak.

## Durability, interruption and exclusions

One OS-backed batch lease prevents concurrent controllers, including concurrent
recovery. SQLite progress uses WAL/FULL. Each model call appends/fsyncs its actual
request and complete InferenceResult before validation; committed workflow
checkpoints append their state/attempt/routing/validator telemetry. Final per-run
JSON is fsynced and atomically renamed, then committed to the progress database.
A crash after final-file rename is recovered by adopting that file, not rerunning.
Completed-file digest/identity mismatch is corruption and aborts the batch.

A started cell lacking a durable final record cannot restart automatically.
After the old controller exits, `--recover-interrupted` explicitly seals it as
INFRA_INTERRUPTED, preserving partial/torn events and checkpoint state. Continue
unstarted cells; do not execute the same logical ID again. This conservative main
benchmark resume policy differs from the controlled checkpoint-effectiveness
experiments, where resuming a known fault is the intervention. Any later rescue
run needs a separately named exploratory deviation and cannot replace a primary
cell. There are no hidden inference retries or selective reruns.

No exclusion for model/validator failure, calibration abstention, refusal, timeout,
resource failure, interruption, slow load or surprising output. Before-start
configuration/catalog/hardware failures leave pending cells and pause the batch.
Malformed/corrupted evidence stops recomputation, never silently drops a record.
Explicit finalization of pending cells, missing-data costs and sensitivity follow
the statistical plan. Infrastructure and semantic/model failures are distinguished.

## Readiness versus authorization

Stage 6C runs only network-free mock execution on development inputs plus unit
fault simulations. These are labeled simulated, not scientific measurements.
No held-out corpus is sent to a model or mock executor. The existing Stage 6B
dev-only adapter guard remains unchanged; the new gated controller is separate.
No paid API or task-specific routing is allowed. No tag is created in this stage.

## Pre-execution audit clarification (Stage 6D.0)

The freeze also pins uv.lock, pyproject.toml, .python-version and the complete
repository Python import inventory. Runtime dependency versions must match the
lock; extra importable source is rejected. Actual generation requests are checked
against the frozen configuration before execution. No routing/generation values
were changed. Interrupted development provenance is explicit, not inferred from
the split. Secondary comparisons cannot set the confirmatory-primary result.

Use `--batch-size N` to pause only between completed cells; pending cells keep
their original order and identities. The next invocation skips completed/sealed
cells. This is a safe prefix boundary, not permission to select or replace cells.
The held-out tag gate still applies before any execution.

Explicit `--live-dev --dev-plan PATH` is reserved for bounded, declared development
preflight. It uses the same frozen execution engine with real inference, and has
a separate namespace from simulated evidence. It cannot substitute a dev plan
for the held-out matrix. Recovery/scoring retain genuine versus simulated mode;
unknown provenance stays unknown. All modes refuse outputs inside the dataset.

## Authorized execution phases (Stage 6D, before bench-v1)

The author authorizes Stage 6D base A-F execution only. Use --base-only for
execution and scoring. This is a stable projection of runs.jsonl onto exactly
A, B, C, D, E, F: 2,592 executions, retaining each original identity, sequence,
relative task/strategy/regime/repeat order and all configuration values.
The 2,160 named control executions remain registered but deferred to Stage 6E
until base evidence review. They do not count as missing base cells. No named
control may execute during Stage 6D; use a separate base output namespace.
The complete 4,752-row blueprint remains unchanged. Phase separation changes
cross-phase timing/interleaving from the original combined scheduling proposal;
all cells still start cold, but time-varying host conditions may differ. Disclose
that scheduling deviation rather than claim controls were interleaved with base.
No held-out inference existed when this operational change was frozen.

## Stage 6D.1 scheduling amendment proposal (not accepted)

See [SCHEDULING_AMENDMENT.md](SCHEDULING_AMENDMENT.md). This pre-execution
proposal supersedes the rejected stable-projection scheduling instructions only
if accepted. Its base design passes an independent Williams/continuous-carryover
audit; the current full/control candidate still fails fine-stratum position gates.
No hypothesis, scoring, configuration or held-out result changed. Zero held-out
inference preceded this proposal. Do not tag/execute until full validation passes.
