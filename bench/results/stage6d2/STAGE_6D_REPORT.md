# Stage 6D.1: counterbalanced scheduling correction and execution gate

Date: **2026-12-09 (Asia/Calcutta)**. Work crossed the date rollover.
**BASE PROPOSAL VALIDATED; FULL/CONTROL METHODOLOGY GATE FAILED.**
No scheduling correction commit/push or bench-v1 tag was made. Held-out execution
remains **0/2,592**, with every base cell pending, not finalized missing. The
explicit instruction to stop before tagging on methodological failure was followed.
This is an acceptance audit, not a completed benchmark report.

## Recovery and root cause

HEAD/origin remain `7f342de6452c83c57de6909696de87f567e1f3d1`. The original v3
specification, preregistration, statistical plan, benchmark protocol and prior
Stage 6D report were read. Existing Stage 6D changes and evidence were preserved
before edits in recovery_snapshot.zip, prior_versions/, rejected_full_runs.jsonl
and rejected_base_runs.jsonl under bench/results/stage6d1.

The old cyclic rotation was over eleven variants. Filtering five controls weights
the retained starts by unequal gaps, destroying the old counterbalance. Cyclic
position rotation also does not generally balance directed predecessors. Base
position counts became 39-156. E was first 156 times and F last 156 times.

**72 is the pooled target**, not the per-regime target. There are 432 base blocks:
216 per regime, 144 per repetition and 72 per regime/repetition. Thus exact
strategy/position targets are 72, 36, 24 and 12, respectively.

## Corrected base proposal and independent audit

Six-row Williams sequences use 0,1,5,2,4,3 and modular translations, with a fixed
seeded symbol relabeling. Family rank f within category and task rank j within
family allocate row `(f+j+2*repeat+3*regime_index) mod 6`. Across a complete
six-row set every strategy occurs once per position and every directed distinct
pair once. References: [crossdes documentation](https://search.r-project.org/CRAN/refmans/crossdes/help/williams.html),
[Williams construction paper](https://www.jstatsoft.org/article/view/v029c01).

| Strategy | Before 1 | 2 | 3 | 4 | 5 | 6 | After 1 | 2 | 3 | 4 | 5 | 6 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A | 40 | 40 | 156 | 117 | 39 | 40 | 72 | 72 | 72 | 72 | 72 | 72 |
| B | 40 | 156 | 117 | 39 | 40 | 40 | 72 | 72 | 72 | 72 | 72 | 72 |
| C | 39 | 40 | 40 | 40 | 156 | 117 | 72 | 72 | 72 | 72 | 72 | 72 |
| D | 40 | 40 | 40 | 156 | 117 | 39 | 72 | 72 | 72 | 72 | 72 | 72 |
| E | 156 | 117 | 39 | 40 | 40 | 40 | 72 | 72 | 72 | 72 | 72 | 72 |
| F | 117 | 39 | 40 | 40 | 40 | 156 | 72 | 72 | 72 | 72 | 72 | 72 |

The independent auditor imports no scheduling generator. It recomputes identity
expectations, missing/duplicate IDs, positions, predecessor/successor matrices,
348 metadata strata and actual continuous adjacency. The base proposal passes:
**2,592 expected unique IDs; zero missing/duplicates**. Position AND within-block
predecessor counts are exact where divisible:

| Stratum | Blocks | Each position / distinct directed pair |
|---|---:|---:|
| Pooled | 432 | 72 |
| Each regime | 216 | 36 |
| Each repetition | 144 | 24 |
| Each regime/repetition | 72 | 12 |
| Category/regime/repetition | 18 | 3 |
| Family pooled | 18 | 3 |
| Family/regime | 9 | 1-2 |
| Family/regime/repetition | 3 | 0-1 |

Nine or three blocks cannot divide equally among six positions; these are nearest
feasible integer bounds. All tasks still receive every strategy/regime/repeat,
so family/category composition is matched independently of order.

A deterministic Euler trail over row transitions orders the 72 blocks in each
regime/repetition. Actual adjacent distinct-strategy counts, including block
boundaries, are **84-85 pooled**, **42-43 within regime**, and **exactly 14 within
regime/repetition**. Self transitions are **11 pooled** and **1-2 per regime/
repetition**. Transitions across gaps in a regime are not invented. Full matrices
are in final_base_schedule_audit_v2.json.

Repetitions remain 0,1,2 and first regime alternates: three repeats necessarily
give a 2-versus-1 first-regime count. This proposal changes task-level regime
alternation into regime/repetition strata while preserving P1-A single-model and
P1-B two-model semantics. Every cell remains cold initially: existing runner code
unloads approved models and verifies absence. Within-workflow warmth/keep_alive
is unchanged. No warm-between-cell condition exists. Batches of 72 would end
after twelve complete six-strategy blocks; they need not contain paired regimes
for six tasks. **No batch was executed.**

## Full/control candidate remains invalid

The proposed full blueprint has 432 six-strategy base blocks (2,592 executions)
then 432 five-control blocks (2,160), totaling **4,752 original unique IDs**.
Phase identity sets are disjoint and their union matches the old blueprint.
It does not claim eleven-position interleaving balance. Time/phase effects could
confound comparisons with later controls and must not be hidden by pooling.

The odd control candidate uses complete ten-row Williams cycles plus remainder
orders. Pooled position/within-block directed counts are 86-87; positions are
43-44 per regime and 14-15 per regime/repetition. Finer checks still fail:

| Control stratum | Observed position range | Feasible nearest range |
|---|---:|---:|
| Synthesis/P1-A/repetition 0 | 2-4 | 3-4 |
| family_005 pooled | 1-7 | 3-4 |

The final full audit **FAILS with 297 stratum violations**. These extra
imbalances are not established as unavoidable and are not waived. An early audit
omitted some fine control-stratum gates; its prior pass is preserved but must
not be cited as full acceptance. The final strengthened audit supersedes it.

All bounded search inputs/results are preserved. UNKNOWN is a search-budget
outcome, not an impossibility proof. INFEASIBLE applies only to its explicit
restricted construction/assignment model. Small remainder results establish
bounds within the chosen complete-cycle/remainder construction, not global
optimality or impossibility for every schedule. OR-Tools 9.14.6206 was isolated
from project runtime dependencies. Parallel search is not claimed to reproduce
the same first witness; schedule emission from frozen metadata/certificate/seed
is deterministic.

The base Williams balance does **not** depend on interleaving controls. What
remains unestablished is a valid full/control correction under the declared strata
and phase constraints. No proof that interleaving is intrinsically necessary was
obtained, and no controls were executed as a workaround. Further full-design
validation is required before publication/tagging.

## Amendment, unchanged configuration and hashes

SCHEDULING_AMENDMENT.md is explicitly **proposed, not accepted**. Prior
preregistration/SAP/protocol bytes were preserved; current documents link the
proposal. Zero held-out inference or performance results preceded it. Only static
identifiers/categories/families were used. There was no performance-driven
selection, hypothesis/scoring change, task-specific routing, dataset/calibration
edit, model change or generation/budget change. experiment.json bytes still
match the published HEAD exactly. Strict unresolved handling remains unchanged.

The allocation metadata matches the original frozen dataset identifiers. Two
reconstructions, including reversed input ID order, reproduce the emitted full
plan exactly. All run identities are retained; order/block/position/cold-start
metadata are the proposed changes. **105 candidate artifacts** verify, but hash
integrity does not imply scientific acceptance.

| Artifact | SHA-256 |
|---|---|
| Unaccepted candidate freeze | `b81b3284e659b75ba42f88bfd56d436a47bce2af320d6c460c01e7854a571160` |
| Candidate full schedule | `513557efda471f12078bbfcc40c57b92e675c9be2e11ff709d094ad2c094412d` |
| Validated base proposal | `49ed77836ab66f148341af5f400792860753f0065cabaa558646523c9ebdfa3b` |
| Allocation metadata/certificate | `ed69090c6e19627d501a3416531492760ba18d4bd6cbc10b7e4b5a8aeba1f8b7` |
| Dataset manifest | `834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212` |
| Calibration | `f702a360c88151607646fc41d6c12b555d6abb8d0b87516c315ba5462d05aaa4` |

Original accepted/rejected freezes and historical experimental evidence remain
preserved. Held-out activation now requires the independent FULL audit even with
a matching tag. A regression proves failure blocks output creation/activation.

## Technical gates, Git/CI and actual execution

**334 tests passed, 3 existing opt-in skips**; strict mypy **89 files**, Ruff **201
formatted files**. Locked offline sync, historical 6B/6B.1/6B.2 reproduction,
current v4 historical verification, dataset validation, candidate freeze checks,
evidence/credential-pattern scan and git diff --check pass. Raw outputs are in
quality_gates.json. Five new regressions cover Williams pairs, old rejection,
corrected base/continuous carryover, a fixed rejected-control fixture and the
pre-activation methodology guard. Final fixture-only verification also passes.
They do not claim that the corrected full schedule passes.

Independent base audit exit: **0**. Independent full audit exit: **1**.
**Overall acceptance therefore fails despite technical passes.**

HEAD/origin remain **7f342de6452c83c57de6909696de87f567e1f3d1**. Hosted
[CI 48045137340](https://github.com/pratik-tarmale/switchboard/actions/runs/48045137340)
is successful on Ubuntu and Windows for that published baseline, not these
uncommitted changes. No correction commit/push was made because methodology
failed. Local and remote **bench-v1 are absent**; no final experimental tag commit
has been selected.

Held-out starts/completions: **0/0**. Pending base cells: **2,592**, not finalized
missing. Controls executed: **0**. No new inference latency, token, model-use or
benchmark resource measurements exist. Metadata-search CPU work is not benchmark
compute. Genuine annotations remain zero, agreement undefined, and prior semantic
review remains pending. No paid API, destructive Git operation or fabricated
result occurred. All new Stage 6D.1 changes/evidence remain uncommitted.

## Exact safe handover

There is **no safe immediate benchmark resume command** while the full gate fails.
STAGE_6D_HANDOVER.md contains persistent state. A safe audit command uses a fresh
output filename to preserve prior evidence:

```powershell
$env:UV_CACHE_DIR = 'C:\switchboard\.uv-cache'
uv run python scripts/audit_schedule.py --plan bench/configs/bench_v1/runs.jsonl --metadata bench/configs/bench_v1/schedule_allocation.json --write bench/results/stage6d1/review_after_correction.json
```

After a corrected full design passes independent and technical gates, commit it
separately, verify remote/hosted CI, tag the exact experimental commit once and
perform hardware preflight. Only then the future start/continue command is
`uv run python scripts/run_stage6d.py`. The future --recover-interrupted option
requires prior controllers to have exited; it seals uncertain starts, never
replays them. There are currently no started cells to recover.
