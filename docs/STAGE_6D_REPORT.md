# Stage 6D.2: final control-schedule resolution

Date: 2026-12-09 (Asia/Calcutta). This is a pre-execution scheduling amendment;
no held-out inference or performance results were accessed before its completion.
The independent methodological gate now passes. Publication, hosted CI, annotated
bench-v1 verification and safe hardware admission remain required before inference.
At this report revision, held-out starts/completions are **0/2592**, controls **0/3888**.
The earlier rejected report and all schedules/audit attempts are preserved under
bench/results/stage6d1 and stage6d2, including recovery_snapshot.zip/prior_versions.

## Diagnosis of all 297 failures

The prior five-control pool was the wrong experimental comparison unit. Its
construction also caused genuine position defects: a family had counts 1-7 versus
nearest feasible 3-4. All 297 failed stratum checks are classified independently in
bench/results/stage6d2/failure_classification_release_v3.json, with expected/observed
position and predecessor matrices, affected arms, regime/repetition conditions,
and feasibility flags for every failure. All 297 are position defects; none was a
historically gated predecessor defect (ungated predecessor defects are still
reported). 185 checks condition on regime, 213 on repetition; these overlap.
Exact five-way equality is arithmetically impossible in all 297, but does not excuse
excess imbalance. Filtering an eleven-arm cyclic order caused the original base
39-156 position counts; balancing that unrelated five-control projection cannot
supply contemporaneous E/F references. No rejected failure was silently waived.

## Final schedule architecture and counts

| Panel | Arms | Executions | Pooled position / distinct within-block pair |
|---|---|---:|---:|
| Base | A B C D E F | 2592 | 72 |
| No escalation | F reference, E_noesc | 864 | 216 |
| Ablations | E reference, E_minus_residency, E_minus_budget | 1296 | 144 |
| Retention | E/F 5m references, E_keepalive0/F_keepalive0 | 1728 | 108 |
| Total | 15 panel arms x 72 tasks x 2 regimes x 3 repeats | 6480 | panel-specific |

Controls/references total 3888 = original 2160 controls + 1728 necessary references.
The shared E ablation reference avoids 432 extra executions. References solve a
scientific timing confound; no run is added merely to satisfy an unrelated pooled
balance target. Original 4752 identities remain and new references alone acquire
panel-specific IDs. Base-only execution is authorized now; controls remain subject
to separate approval after base review and must follow their own frozen order.
The active amended matrix is schedule_allocation.json.registration and runs.jsonl;
the unchanged experiment.json retains the historical 4752 registration field as
part of the original base configuration identity. Runtime selection uses phase,
not that historical count or the strategy name of reference cells.

The accepted base is byte-identical: SHA-256
49ed77836ab66f148341af5f400792860753f0065cabaa558646523c9ebdfa3b.
Its generator base_blocks is unchanged. Base pooled positions are now [72,72,72,72,72,72]
for each A-F row, versus the rejected matrix:

| Arm | Before positions 1-6 | Accepted positions 1-6 |
|---|---|---|
| A | 40 40 156 117 39 40 | 72 72 72 72 72 72 |
| B | 40 156 117 39 40 40 | 72 72 72 72 72 72 |
| C | 39 40 40 40 156 117 | 72 72 72 72 72 72 |
| D | 40 40 40 156 117 39 | 72 72 72 72 72 72 |
| E | 156 117 39 40 40 40 | 72 72 72 72 72 72 |
| F | 117 39 40 40 40 156 | 72 72 72 72 72 72 |

Each base regime has position/pair counts 36; regime/repetition has 12. New panel
counts per regime are 108/72/54, and per regime/repetition 36/24/18. Every panel
contains all matched task/regime/repetition identities with no duplicates/missing.
Four independently audited panels each cover 348 metadata strata. Full fine-stratum
position, predecessor and successor matrices are in full_panel_audit_release_v3.json.
Regeneration from reversed input identities produces the same schedule.

Two-, three- and four-arm Williams designs plus deterministic Eulerian ordering
provide exact balance where feasible, including physical block boundaries. For
three-arm 3k-block exact-column strata, directed counts must be 2a and 2b with
a+b=k. Odd k makes equality impossible; the minimum maximum deviation is one.
Independent exhaustive permutation enumeration proves family/regime/repeat 0/2
and family/regime 2/4 are optimal; pooled family edges are exactly 6. Other
remainders attain floor/ceiling bounds. This is a mathematical correction of a
joint equality assumption, not relaxation of an achievable requirement.

| Panel | Actual pooled continuous distinct predecessors | Self predecessors |
|---|---:|---:|
| Base | 84-85 | 11 |
| No escalation | 326-327 | 105 |
| Ablations | 192-193 | 46 |
| Retention | 134-135 | 28-29 |

These are separate opportunity classes, not equal-exposure bins. Actual per-regime
and repetition matrices pass their minimum bounds. Three inter-panel transitions
are recorded separately. No artificial adjacency is constructed across gaps.

## Preserved scientific comparisons

Every cell starts with approved models absent. P1-A/P1-B within-workflow residency,
keep_alive, resource guards, model digests, routing, calibration support, dataset,
inference settings/budgets, evaluator and scoring criteria are unchanged. No tuning
or performance-driven arm selection occurred. Control paired comparisons use the
same panel/task/regime/repetition reference; mixed-panel analysis is rejected.
Additive panel timing differences cancel within each pair. Cold starts and matched
short blocks plus balanced ordering reduce carryover; nonlinear time interactions
remain a limitation. A synthetic offset regression verifies analysis behavior,
not empirical equality of timing. New reference observations do not inflate primary
sample size. Dependence remains clustered by 24 document families, repeats averaged
within task, original NI margin -0.03 and descriptive secondary/multiplicity policy.
Human annotations remain zero, agreement undefined; unresolved cases retain strict
zero scoring and the registered sensitivity analysis. No annotations are fabricated.

## Freeze, verification and publication gates

The 108-artifact manifest and full schedule hashes are listed below. Historical
manifest revisions, rejected schedules, every audit/gate attempt and raw evidence
are preserved. No source/configuration dependency is silently changed. Regression
coverage includes rejected schedules, all 297 classifications, accepted base bytes,
all panel strata, minimum-imbalance proofs, paired timing offsets, mixed-panel
rejection, controls-only mock orchestration/scoring and blinded exports.

The first full gate run passed 340 tests/3 opt-in skips. The second retained attempt
had 339 passes/3 skips and a mocked Stage 5C resume subprocess timeout after a
76038-second elapsed suite run. No correctness criterion or timeout was relaxed.
The next complete release gate attempt is recorded separately in
bench/results/stage6d2/release_quality_gates_v3.json; all 15 commands pass: **340 passed, 3 opt-in skips in 57.96 s**;
strict mypy 91 files, Ruff 209 formatted files. Its actual outcome controls
publication. Gates include locked offline sync, no-cache Ruff lint/format, strict
nonincremental mypy for 91 files, pytest, all three historical/current scoring
reproductions, dataset/freeze validation, evidence/credential scanning, independent
schedule audit, exhaustive minimum proof, classification and git diff checks.

Pre-publication HEAD/origin is 7f342de6452c83c57de6909696de87f567e1f3d1.
Baseline hosted CI 48045137340 passed Ubuntu and Windows. This does not certify
these candidate changes: new commit, exact remote hash, new Ubuntu/Windows CI and
annotated tag verification must be recorded before launch. No bench-v1 exists at
this pre-publication revision. Runtime results and publication status follow below
only when actually observed.

## Safety, execution and recovery

Stage 6D0 live development evidence (13 normal cells plus one deliberate
interruption) remains the measured feasibility basis; mocks are not performance
measurements. Existing development estimates are conditional, not guarantees:
about 15.6 controller hours for the earlier full matrix, reserve about 32 machine
hours. The added 1728 references require additional time/storage if later approved;
base remains unchanged. No benchmark duration can yet be measured. Read-only
Stage 6D2 preflight records Ollama 0.40.21, matching pinned digests, empty model
residency, 4307312640 bytes available RAM, 7760 MiB free VRAM and 49 C GPU with
hardware thermal slowdown inactive. Recheck before actual launch.

The base supervisor runs 36 recoverable prefix batches of 72 cells (12 complete
six-arm blocks). Uniform cold floors: RAM1536 MiB / VRAM4850 MiB; warm floors:
RAM1024 MiB / VRAM256 MiB; disk >=8 GiB, with supported hardware thermal slowdown
causing a stop. Each batch independently verifies/scores durable records. Failed,
interrupted and successful outcomes are retained; no unfavorable cell is replayed.
No configuration may change after freeze. A failed child pauses without retry.

After tag and safety verification, exact normal recovery/start command:
`uv run python scripts/run_stage6d.py`

Read-only progress: `uv run python scripts/run_stage6d.py --status`.
Only after an interrupted process is confirmed dead, seal uncertain started cells
and continue pending identities with
`uv run python scripts/run_stage6d.py --recover-interrupted`.
Never launch a second controller while an OS-backed lease is live. Never execute
controls by filtering base references or changing order. See STAGE_6D_HANDOVER.md.

Freeze manifest SHA-256: `9b52795caa786b1f2199839c08ba65b57365a7d1a8370f3ac9117e7cf68f4ea0`.
Full schedule SHA-256: `2168e22707e35e505cce71fc605e4699be3488d5bce2f74aaffb7b92102bfc5d`.
