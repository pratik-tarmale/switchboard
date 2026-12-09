# Stage 6D.1 proposed scheduling amendment

Status: PROPOSED / NOT ACCEPTED. Zero held-out inference; no bench-v1 tag.
The base correction independently passes. The full/control proposal fails finer
position-stratum validation. Do not freeze, publish/tag or execute this proposal.

## Scientific basis and exact strata

The original eleven-variant cyclic rotation balanced eleven slots only. Deleting
five controls weights the retained cyclic starts by unequal gaps; it loses balance
and does not balance directed carryover. Before: base position counts 39-156.

Six-treatment Williams rows use 0,1,5,2,4,3 and modular translations. Across six
rows every treatment occupies every position once and every directed distinct
pair occurs once. See the [crossdes Williams documentation](https://search.r-project.org/CRAN/refmans/crossdes/help/williams.html)
and [construction paper](https://www.jstatsoft.org/article/view/v029c01).

For each category rank families f=0..5 and tasks within family j=0..2. The base row
is (f+j+2*repeat+3*regime_index) mod 6, followed by a frozen seeded symbol relabeling.
This gives position AND within-block directed predecessor counts exactly 72 pooled,
36 per regime, 24 per repetition, 12 per regime/repetition, 3 per category/regime/
repetition, and 3 per family pooled. A family/regime has nine blocks, so 1-2 per
cell is the exact feasible integer range; three-block strata necessarily have 0-1.
The 72 target is pooled, not a per-regime target.

Each regime/repetition has 72 blocks and 12 of each row. A deterministic Euler
trail over two copies of every directed row-to-row edge, deleting 3->0, assigns
block order. Six distinct seeded row translations are used across the six strata.
Every continuous distinct-strategy transition occurs 84-85 times pooled, 42-43
within a regime, and exactly 14 per regime/repetition. Self transitions are 11
pooled and 1-2 within a regime/repetition. These include actual block boundaries;
no fictitious transitions across gaps/other regimes are counted. Repetition order
is 0,1,2; first regime alternates. Three repetitions cannot split the first-regime
count evenly: two versus one is unavoidable. This changes the old task-level
regime alternation; one/two-model capacity semantics and cold starts are unchanged.

## Full/control candidate and unresolved gate

The proposed full blueprint is phase-specific: 2,592 base executions, then 2,160
controls after review. Its identity set remains exactly the original 4,752 IDs.
The candidate is NOT a balanced eleven-slot interleaved design, and claims no
such property. Treating its base as an independently balanced phase is transparent;
it does not restore the original eleven-treatment interleaving. Controls versus
base could additionally be confounded by time/phase; no new causal claim is made.

The odd five-control candidate uses seven complete ten-row Williams cycles plus
two certified remainder orders for each 72-block regime/repetition. Pooled positions
and directed pairs are 86-87; position counts are 43-44 per regime and 14-15 per
regime/repetition. Some aggregate directed-pair counts are 42-45 per regime. The
complete-cycle/remainder search proves tighter joint remainder bounds infeasible
within that construction, not that all possible schedules are impossible.
The current candidate still fails category/family position bounds; those extra
imbalances have NOT been justified as unavoidable. The full methodology gate fails.
Do not replace the stricter audit with pooled counts to obtain acceptance.

Larger single-worker bounded solves returned UNKNOWN, which is not an infeasibility
proof. Small restricted construction/assignment problems produced exact INFEASIBLE
or construction certificates; their scope is explicit in preserved source/output.
Parallel certificate search is not claimed to reproduce the same first witness.
Given the frozen metadata/certificate, schedule emission is deterministic, and
independent audits recompute counts without calling its generator. OR-Tools was
used only in an isolated pinned tool environment (9.14.6206); no project dependency
or experimental inference dependency changed. All attempts are preserved.

## Unchanged scientific/execution contract

Zero held-out inference and zero access to held-out performance results preceded
all amendment work. Only task/family/category identifiers were used for allocation;
no answers, model outputs or latency results selected a schedule. Hypotheses,
quality margin, statistical method, evaluator, dataset, calibration, routing,
model digests, budgets and generation settings are unchanged. No task-specific
model routing was added. Every executed cell would still unload approved models
and verify empty residency before starting, then use original resource guards.
There is no warm-between-cell condition; within-workflow warmth follows existing
P1-A/P1-B capacity and keep_alive semantics. No cell identity has been duplicated
or changed. Only ordering/block/position/cold-start metadata are proposed to change.

Prior documents, rejected full/base schedules, their independent failures, the
validated base proposals and every unsuccessful control attempt are preserved
under bench/results/stage6d1. All changes remain uncommitted until full acceptance.
