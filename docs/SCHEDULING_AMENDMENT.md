# Stage 6D.2 pre-execution scheduling amendment

Date: 2026-12-09 Asia/Calcutta. Finalization requires technical/methodological gates,
remote CI and bench-v1 before inference. Zero held-out inference/performance results
preceded this amendment. Hypotheses, margins, evaluators, dataset, calibration,
routing policies, model digests and every inference budget/setting are unchanged.

## Accepted base is immutable

The 2,592-cell base is byte-for-byte identical to the Stage 6D.1 validated plan:
SHA-256 49ed77836ab66f148341af5f400792860753f0065cabaa558646523c9ebdfa3b.
The generator's base_blocks function is unchanged. Its Williams/Eulerian design
retains exact positions 72 pooled, 36/regime and 12/regime/repetition, all original
IDs/order, plus balanced actual continuous predecessors. It is stored separately
as base_runs.jsonl and pinned by the activation gate. No base rebuild was needed.

## Why the five-control pool was rejected

An independent recount classifies every one of the 297 failures: all are position
defects, none is a historically gated predecessor defect. Of the failed checks,
185 condition on regime and 213 on repetition. Exact five-way equality is
arithmetically impossible in each, but that does not excuse avoidable excess
imbalance. The old 1-7 family positions versus feasible 3-4 remain genuine defects.
More fundamentally the five controls were not a scientific comparison panel:
E_noesc requires F, both ablations require E, and retention requires E/F at both
keep_alive settings. Balancing unrelated controls alone cannot supply references.
A cold model start does not equalize hardware time between separate study phases.
The rejected schedules, exact matrices and prior audit assumptions remain archived.

## Contiguous matched comparison panels

| Panel | Arms | Executions |
|---|---|---:|
| Primary base | A, B, C, D, E, F | 2592 |
| No escalation | F reference, E_noesc | 864 |
| Joint ablations | E reference, E_minus_residency, E_minus_budget | 1296 |
| Retention | E/F references at 5m, E_keepalive0/F_keepalive0 | 1728 |
| Total | 72 tasks x 2 regimes x 3 repeats x 15 panel arms | 6480 |

Control panels total 3888, comprising the original 2160 control cells plus 1728
predeclared reference cells. These references are necessary for contemporaneous
paired comparisons, not padding to meet a pooled balance target. Sharing E between
the two ablations avoids an unnecessary extra reference. Keeping panels physically
contiguous avoids the invalid virtual-panel filtering/carryover shortcut. There
is no claim of a globally minimum run count across every conceivable design;
this is the smallest direct contiguous-panel correction with these three panels.
All original 4752 identities remain; new references alone receive identities
including reference_panel. Repeated E/F settings in separate panels are planned
reference observations, not retries or replacements. No result triggered them.
Only the base may begin now; control execution still requires separate approval
and base evidence review. No additional control computation is authorized by the
base start. The controls-only CLI requires an explicit after-review flag.

Every panel block contains the same task, repetition and residency for all its
arms, physically adjacent, with the same template/input/evaluator and hard budgets.
Each cell starts with approved models absent; standard P1-A/P1-B capacity and
within-workflow keep_alive semantics are unchanged. Routing ablations alter only
the already declared prediction terms. Reference cells use the exact original
E/F policies/configurations. No task-specific routing is introduced.

## Algebraic designs and unavoidable remainder proofs

Use two-row Williams for no-escalation, six-row Williams for the three-arm
ablation panel, and four-row Williams for retention. They are generated from
metadata and frozen seeds, without a solver dependency. An Eulerian row trail
balances actual machine adjacency, including block boundaries. Exact position
and within-block predecessor counts at regime/repetition are respectively 36,
24 and 18 per panel; pooled counts are 216,144,108. All fine category/family
position strata attain exact equality or the minimum floor/ceiling range.

For the three-arm panel, exact columns for 3k blocks force constant forward-row
multiplicity a and reverse-row multiplicity b, with a+b=k. Directed counts are
2a and 2b. If k is odd, equal predecessor counts k are impossible. The minimum
maximum deviation is one, attained by k-1,k+1: family/regime/repetition has 0/2;
family/regime has 2/4. Pooled family (18 blocks) has exact count 6. Exhaustive
independent enumeration over all six permutations for 3 and 9 blocks verifies
both feasibility and the minimum, not merely the generator's chosen rows. This
corrects an inappropriate joint equality assumption, without waiving real defects.

For other integer remainders, an N-observation m-cell contingency cannot be
uniform unless m divides N; floor/ceiling gives the smallest range. The audits
apply this to actual distinct/self predecessor exposure totals separately, without
claiming these different opportunity classes must have identical counts.
Actual pooled continuous off-diagonal counts are 326-327 for no-escalation,
192-193 for ablations, and 134-135 for retention. Pooled self counts are 105,
46, and 28-29. Conditional regime and repetition matrices are independently
recounted. Three boundaries between different panels are recorded separately,
not invented as within-panel transitions. Panel starts are cold and uniformly
guarded. No claim that arbitrary nonlinear hardware drift is absent is made.

## Statistical matching and timing comparability

The primary estimand uses only base E/F. Secondary comparisons use references
from the SAME panel, task, regime and repeat. Cross-panel pooling/comparisons are
rejected in code. Thus arbitrary additive panel/time offsets cancel in each paired
difference; a synthetic regression demonstrates this property (not a measurement).
The retention four-arm panel supports 5m-versus-zero contrasts within its own time
block; it does not compare a later zero-retention arm to an earlier base reference.
Contiguous short matched blocks and counterbalanced actual predecessors address
order/carryover; transient strategy-by-time interactions remain a disclosed
limitation, monitored with unchanged resource gates. Large unexpected pressure
pauses execution rather than modifying a configuration or selecting repeats.

Three repeats remain dependent within task; all comparisons retain family-cluster
bootstrap and the original descriptive/confirmatory scope. Shared E references
within the joint ablation panel are not independent samples, and the primary
sample size is not inflated by references. Secondary human review exports and
routing diagnostics are separated by panel. The binary evaluator is unchanged.
No new confirmatory hypothesis or unregistered significance test is added.

Independent audits do not import a generator: they check identities, matching,
contiguity, position, predecessor, regime/repetition/category/family matrices,
minimum exceptions and continuous adjacency. Rejected pools still fail. Unblinded
human scores remain unavailable; zero annotations means undefined agreement.

The matrix field in the unchanged experiment.json is the historical 4752-cell
registration retained as part of the immutable base execution-configuration
identity. The active amended matrix is schedule_allocation.json.registration and
runs.jsonl (6480); runtime does not use the historical count to select cells.
This explicit separation preserves accepted base IDs and every execution value.
