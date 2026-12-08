# Stage 6D.0: final freeze and execution readiness

Date: 2026-12-08 (Asia/Calcutta). **Ready for final human review, with limitations below.**
Stage 6C is separately committed and pushed as
`d39a71d599fb5850574d0319585f1d0996d6d9b0`, the **exact proposed bench-v1 commit**.
Stage 6D.0 files remain uncommitted. No tag was created; held-out inference is zero.
This report authorizes no held-out execution. It does not claim adaptive superiority,
completed human adjudication, a second hardware profile or final project acceptance.

## Independent protocol audit and matrix

Read the original v3 specification (Sections 1, 5, 7, 8, 13), PREREGISTRATION,
STATISTICAL_ANALYSIS_PLAN, BENCHMARK_PROTOCOL and STAGE_6C_REPORT, together with
ADR-0029 and historical Stage 6B/6B.1/6B.2 scoring evidence. The specification,
strict ground truth and negative findings were retained.

| Component | Exact decomposition | Executions | Purpose |
|---|---|---:|---|
| A-F base | 72 tasks x 6 strategies x 2 regimes x 3 timing repeats | 2,592 | Fair baseline and primary E/F comparison |
| E_noesc | 72 x 1 x 2 x 3 | 432 | Match F's zero escalation to separate step routing from repair opportunities |
| E_minus_residency | 72 x 1 x 2 x 3 | 432 | Remove predicted residency costs, retain real residency and safety |
| E_minus_budget | 72 x 1 x 2 x 3 | 432 | Remove prediction-budget constraints, retain hard runtime guards |
| E_keepalive0 / F_keepalive0 | 72 x 2 x 2 x 3 | 864 | Declared retention manipulation / switching control |
| Total | 72 x 11 x 2 x 3 | **4,752** | 4,752 unique frozen run IDs |

There are **864 base cells before repeats** and **2,376 executions per regime**.
Each of eleven variants has 432 executions. A is fixed SMALL; B fixed LARGE;
C the declared fixed mixed-step baseline; D deterministic rule routing; E adaptive
step routing; F request routing. They distinguish model capacity, fixed placement,
transparent rules and adaptive granularity. No new controls were added.

Three repeats are required by specification Section 7. With temperature 0 and
seed 42 fixed, they measure timing/implementation variation; they are not three
independent quality samples. P1-A and P1-B are one hardware profile with different
residency limits. Every cell begins cold. The 432 P1-B keep_alive=0 executions
are potentially mechanistically redundant with the single-residency retention
control: no between-call coexistence should persist. They remain predeclared
manipulation/null checks, not additional primary evidence. Removing them now
would change the reviewed matrix; their limited scientific contribution is explicit.
Learned-router, P2 and new exploratory/fault benchmark arms remain deferred.

Primary: E-minus-F on P1-A. Quality non-inferiority requires the one-sided 95%
lower bound strictly above **-0.03**, and the wall-time 95% interval wholly below
zero with no missing measured latency. Full H1 also requires inference-time and
p95 interval upper bounds below zero. H2 break-even and H3 residency ablation are
mechanistic secondary analyses. E_noesc/F and all other secondary comparisons
have descriptive intervals, without extra unadjusted confirmatory claims. P1-B
cannot replace P1-A. The intersection rule does not select a favorable endpoint.

Average repeats within task, pair strategies within task/repeat/regime, and resample
**24 families containing 72 tasks**, 10,000 paired draws, seed 20261209. Task-only
bootstrap is diagnostic. Do not pool regimes or treat 216 repeats as independent.
The degenerate-bootstrap safeguard remains; 24 clusters provide approximate,
limited uncertainty. Even independent 72 zero-loss trials give a 4.08% one-sided
loss bound, larger than the 3-point margin; 24 family units give 11.73%. An
inconclusive or negative primary result is scientifically acceptable.

E/E_noesc/F retain the exact same 188-episode, 41-family calibration and support
rules. Prompt extrapolation has unknown quality (n=0, no mean, [0,1]); the declared
structural LARGE fallback is explicit, never an invented success probability.
Unsupported evidence/schema/output features still abstain. F uses causal capped
approximations before future outputs exist; E sees completed upstream outputs.
The shared uncertainty cells do not make F's whole-plan bound and E's local
threshold identical workflow guarantees. This is disclosed, not tuned away.
No expected answer, future result or task-specific model route enters execution.
Calibration uncertainty remains separate from execution safety.

FAIL, UNRESOLVED, missing and interrupted cells score zero. Correct refusal or
abstention is judged against frozen expected decisions. Runtime ANSWER alone
cannot pass. Missing wall receives a labeled 120,000 ms analysis-cost imputation,
never a measurement; missing wall blocks the primary savings claim. Unresolved
asymmetric sensitivity remains frozen. No outlier removal, selective retries,
threshold changes or frozen-ground-truth edits are permitted.

## Freeze verification and corrections before the Stage 6C commit

All **80 original frozen artifacts** and all **300 original evidence-map entries**
matched before repair. A complete 370-file union snapshot is preserved in
`bench/results/stage6c/pre_freeze_audit/accepted_candidate_snapshot.zip` and the
Stage 6D.0 recovery archive. Earlier freeze revisions, scoring and gate attempts
remain intact. The original evidence map describes that original snapshot;
it is not misleadingly rewritten to describe changed audit sources.

The independent audit found five readiness defects: dependency locks/full source
inventory omitted from the freeze; interrupted real development cells inferred
as simulated from their split; no safe bounded batch stop; no explicit bounded
real-development runner entry point; secondary results able to carry the primary
endpoint flag. Stage 6C now closes those gaps, rejects mixed simulated/genuine
namespaces and dataset output paths, and checks actual generation requests.
General regressions cover the repairs. Routing/generation values, evaluator
criteria, calibration and **all 4,752 run identities remain byte-identical** to the
accepted candidate, independently checked against the archived original.

The superseding freeze has **100 artifacts**. Freeze-manifest SHA-256:
`3cb6b40b078ba3b20a31ad308df45a111128331d0fbf178e89eb3bd253d22dbf`.
Dataset-manifest SHA-256:
`834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212`.
Calibration SHA-256:
`f702a360c88151607646fc41d6c12b555d6abb8d0b87516c315ba5462d05aaa4`.
The freeze covers original specification, six method documents, complete repository
Python source inventory, evaluator, configuration, model identities, calibration,
uv.lock, pyproject.toml, .python-version and byte-preservation attributes. Eleven
installed runtime dependency versions match the locked graph. All frozen hashes
still match after live preflight; no imported benchmark/source edits followed
that commit. Development preflight instrumentation is separately identified,
uncommitted Stage 6D.0 code, not a hidden runtime dependency of the benchmark.

Pinned SMALL digest:
`65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b`.
Pinned LARGE digest:
`845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`.
Actual catalog and all 28 inference result digests match. Hardware/software:
Windows, Python 3.12.16, Ollama 0.40.21, RTX 4060 Laptop GPU, driver 617.71,
8188 MiB VRAM. Stage 0 used Ollama 0.40.19; prediction/quality transfer uncertainty
remains. No rates, probabilities or routing settings were fitted to this preflight.

The byte-preserved CRLF calibration/evidence produced default staged Git whitespace
warnings. They were preserved rather than rewritten. The CR-aware commit check
`git -c core.whitespace=cr-at-eol show --check HEAD` passes; final working-tree
`git diff --check` also passes. The earlier attribute serialization gate failure
is preserved separately from its corrected passing run.

## Measured live development preflight

Acceptance criteria and the 14-cell plan were written before inference in
`bench/results/stage6d0/preflight_acceptance.json` and `preflight_plan.jsonl`.
Plan SHA-256: `4990c1a488a2a9159f27f3b691acb787bce87651bb573b36347305a0712dbea0`.
Only `dev_w1_att_02_chemistry_bench` and `dev_w2_03_makerspace_3d` were activated.
All eleven variants and both regimes use the actual frozen runner/execution engine,
with unchanged configuration. This is a representative configuration exercise
on two exposed tasks, not a representative quality/performance sample.

Four bounded child attempts completed **4 normal**, **3 normal plus deliberate
exit 86**, **4 normal after explicit recovery**, and **2 normal** cells.
The distinct repeat-1 B cell was deliberately interrupted immediately after its
first real inference_finished event was fsynced, before checkpoint/result creation.
It was sealed INFRA_INTERRUPTED, never replayed. Partial request/result/checkpoint
evidence remains available and carries is_simulated=false. This tests an
interruption after a completed response, not a backend crash mid-generation.

Final accounting: **14 planned, 14 durable records, 0 pending**; 13 COMPLETE and
1 INFRA_INTERRUPTED. SQLite marks all fourteen logical IDs finalized/COMPLETE;
raw result status preserves the failure distinction. All thirteen normal cells
are v4 PASS and ANSWER; strict planned-cell correctness and answer coverage are
**13/14**, with **0/13 selective answer risk**. There are zero unresolved normal
cases and zero calibration abstentions in this tiny preflight. No quality claim
is made from this result. The fault is a strict zero, not excluded as a bad run.

Independent recomputation from raw records exactly matches a second direct v4
evaluation of every completed artifact. No runtime validation result substitutes
for evaluator correctness. Registered missing-wall imputation for the fault is
present only in analysis; it is excluded from all measured timing forecasts below.
No matched E/F comparison exists in this intentionally small configuration plan,
so no paired superiority, matched-correct savings or break-even claim is made.

A duplicate invocation returned `0 new / 14 already_complete / 14 verified`.
Hashes of all fourteen event files and fourteen result files were unchanged.
Observed residency never exceeds one model after inference on P1-A; P1-B reaches
two. Three real evictions were recorded; keep_alive=0 arms really cold-load again.
All 28 calls succeeded: SMALL 9, LARGE 19, 20 cold loads; 17,454 prompt tokens
and 2,768 generated tokens, including the preserved interrupted attempt.
Per-call guards ran (1,612.571 ms total); routing took 136.768 ms across normal
workflows. No physical resource exhaustion or native guard denial was induced.
Denial behavior remains covered by general offline tests, rather than a fabricated
live denial. All thirteen runtime paths retained strict validators and guards.
Final approved-model cleanup reports empty residency and no unrelated models.

Measured workflow wall spans **4.684-14.951 s** across thirteen normal cells;
mean **10.001 s**, median **10.461 s**, p95 **14.044 s**. Sum workflow wall is
**130.014 s** versus **129.806 s** runtime-only, a **207.543 ms** difference.
These are different clock boundaries; the difference is not total orchestration
cost. Total controller exercise wall, including cold setup/unload, process startup,
fault work/recovery, duplicate check, final cleanup and concurrent resource probes,
is **151.543 s**. Its 21.529 s excess over normal workflow time includes real
partial fault computation, so it cannot be labeled pure controller overhead.
All observed model-call wall totals 134.692 s, including the fault call.

There were **137 native samples**, zero probe errors, approximately one per 1.1 s.
Probe wall averaged **101.262 ms**, max **191.044 ms**; sampling can perturb timing.
Minimum sampled available host RAM was **2,102.090 MiB**; peak sampled VRAM use
**5,905 MiB**, minimum sampled free VRAM **2,052 MiB**. These are whole-host/GPU
snapshots, not per-process allocations or continuous maxima. The table attributes
samples between cell_started and its last durable per-run event. Storage is
portable record/events plus checkpoint files; shared journal/batch files are extra.

| Order | Variant | Regime | Task | Workflow wall s | Samples | Min available RAM MiB | Peak used VRAM MiB | Per-run bytes |
|---:|---|---|---|---:|---:|---:|---:|---:|
| 1 | B | P1-A | W1 | 10.720 | 10 | 2498.6 | 4734 | 246380 |
| 2 | B | P1-B | W2 | 8.364 | 7 | 2684.2 | 4734 | 201615 |
| 3 | D | P1-A | W1 | 13.084 | 12 | 2688.8 | 4734 | 337190 |
| 4 | D | P1-B | W2 | 4.884 | 5 | 2788.4 | 1364 | 251835 |
| 5 | E | P1-A | W2 | 10.461 | 10 | 2229.0 | 4734 | 320611 |
| 6 | E_noesc | P1-B | W1 | 9.406 | 9 | 2386.1 | 4734 | 322438 |
| 7 | F | P1-B | W2 | 8.444 | 8 | 2475.1 | 4734 | 288998 |
| 8 | B | P1-A | W1 | unmeasured / interrupted | 6 | 2757.5 | 4734 | 58775 |
| 9 | E_minus_residency | P1-B | W1 | 9.307 | 8 | 2729.1 | 4690 | 324113 |
| 10 | E_minus_budget | P1-A | W2 | 11.263 | 10 | 2485.9 | 4739 | 320672 |
| 11 | E_keepalive0 | P1-A | W1 | 14.951 | 13 | 2702.6 | 4739 | 320247 |
| 12 | F_keepalive0 | P1-B | W2 | 13.439 | 13 | 2540.2 | 4739 | 285385 |
| 13 | A | P1-A | W2 | 4.684 | 5 | 3053.3 | 1369 | 251901 |
| 14 | C | P1-B | W1 | 11.008 | 10 | 2102.1 | 5905 | 280360 |

Total measured logical live-output growth was **3,936,481 bytes (3.754 MiB)**,
including SQLite/checkpoints/shared files; portable record/events were
**2,135,256 bytes (2.036 MiB)**. A separate post-cleanup archive preserves all
31 runtime SQLite/checkpoint files, in addition to portable raw evidence.
These are logical file sizes, not filesystem allocated-block or compressed sizes.

Prediction errors remain findings: primary E's two step predictions have
actual-minus-predicted bias/MAE **-2,988.819 / 2,988.819 ms**; F's one request
prediction **-4,301.229 / 4,301.229 ms**. Other variant diagnostics and denominators
are preserved in independent_analysis.json. There is no paired E/F break-even
threshold in this plan. No model was retuned in response.

## Feasibility and recoverable execution plan

A point forecast weights each variant's observed mean by its 432 planned
executions: **13.379 workflow hours**. Applying the observed exercise/workflow
wall ratio gives **15.594 hours**. A simple all-cells-at-observed-maximum scenario
is **19.735 workflow hours**, about **23.0 hours** with that ratio. Reserve roughly
**32 hours of machine availability** as an operational allowance, not a confidence
interval or worst-case guarantee. These estimates use only one or two observations
per variant, two development tasks, and cannot predict held-out task composition,
thermal throttling, context lengths, failure paths or long-run controller scaling.
The 120-second workflow budget is admission-only: multiplying it by 4,752 gives
158.4 budget-cost hours, **not a hard execution-duration upper bound**.

Linear storage projection: **1.336 GB (1.244 GiB)** logical live-output files and
**0.725 GB (0.675 GiB)** portable records/events. Larger outputs/checkpoints, WAL,
archives, backups and export/review material can exceed this. Require at least
**8 GiB free disk and twice the current projected remaining live-output size**
before each batch (the larger requirement governs), without deleting evidence.
The minimum sampled free disk was 382,790,963,200 bytes (356.5 GiB). Installed
pinned model files total 5,669,149,224 bytes and are separate from new evidence.

Use **36 safe prefix batches of at most 132 newly finalized cells**. Each complete
132-cell block covers six task IDs x two regimes x eleven variants, within one
repeat; twelve batches per repeat, three repeats. Preserve frozen task/regime/
variant order, cyclic rotation and seed. Do not select cells based on outcome.
The measured preflight demonstrated batch size four and interruption/resumption;
132 is a recoverability/storage scheduling choice, not a performance measurement.
Allow about 26 minutes per batch on the point forecast and up to about 52 minutes
under the stated twofold scheduling allowance; neither is a timeout or guarantee.

The following commands are **future-only**, after explicit final acceptance and
a reviewed annotated bench-v1 tag at the exact proposed commit. They were not run:

```powershell
$env:UV_CACHE_DIR = 'C:\switchboard\.uv-cache'
uv run python scripts/verify_stage6c.py  # Before tag only; this verifier asserts tag absence.
uv run python -m bench.runner.run_benchmark_v1 --execute-held-out --output bench/results/bench_v1_main --batch-size 132
# After a confirmed exited/interrupted controller, explicitly seal started cells:
uv run python -m bench.runner.run_benchmark_v1 --execute-held-out --output bench/results/bench_v1_main --batch-size 132 --recover-interrupted
# Independent progress/scoring; pending cells keep analysis INCOMPLETE:
uv run python scripts/recompute_benchmark_v1.py --held-out --output bench/results/bench_v1_main --write bench/results/bench_v1_progress_001.json
```

Before each future batch: run the tag/HEAD/freeze gate (the controller does so),
verify pinned server/model/GPU/software, confirm no other experiment controller,
check disk reserve, and require approved models cold and unrelated models absent.
Native uniform before-cell thresholds are **1536 MiB host RAM / 4850 MiB VRAM**.
Per-call SMALL cold requirements are **1280 / 1450 MiB**, LARGE **1536 / 4850 MiB**;
warm floors remain **1024 / 256 MiB**, with coexistence/eviction policy intact.
A below-threshold before-cell observation pauses pending cells; it does not
selectively admit cheap strategies. After-start guard failure stays a failed cell.

After each batch: verify portable records/progress IDs and hashes, call/result
telemetry, expected prefix count, disk growth, and empty approved-model residency;
copy versioned evidence/SQLite snapshots before continuing. Recompute raw metrics
independently. The last cell remains durable before the controller returns.
Repeated invocation skips all finalized IDs before model setup. A missing
unstarted ID resumes in original order. A started ID lacking final evidence is
sealed explicitly, never replayed to improve quality. A lost/corrupted completed
record is not reclassified as unstarted: preserve bytes and investigate its digest
failure. Pending cells may be finalized only with a documented cutoff/deviation;
no such finalization was used here.

Stop/pause on unreadable resource probes, frozen identity drift, unrelated resident
models, low preflight RAM/VRAM, disk reserve breach/write failure, lease conflict,
corrupt/torn evidence requiring recovery, driver reset, OOM or operator-observed
thermal/physical distress. Do not kill unrelated processes or stress hardware to
test denials. Between-cell stops are preferred; if safety requires immediate stop,
preserve and seal the in-flight cell after controller exit. Do not lower hardware
thresholds, silently retry or selectively repeat poor outputs. Temperature/power
telemetry was not measured; no thermal safety margin or unattended overnight
suitability is established by this short exercise. Operator supervision remains
required. Record any infrastructure pause and cleanup before resumption.

## Genuine semantic adjudication

The immutable BLINDED_REVIEW_INSTRUCTIONS.md remains authoritative. The live-dev
export contains **13 blinded items**, a blank annotation template, worksheet and
rubric, plus a **private unblinding key**. Give only public review files separately
to two independent humans; withhold key, raw traces, strategy/model/latency and
expected labels. Require rubric 0/1/2, grounding/reasoning flags, verdict, notes,
self-attested reviewer ID and explicit UTC time. A third independent human resolves
conflicts. Preserve original versioned submissions and SHA-256; import/reconcile
with bench.protocol.adjudication.reconcile, never edit raw records or gold labels.

Blank import/reconciliation yields **0 annotations, 0 paired reviews**, 13 pending
items, agreement/kappa undefined. This is not a synthetic scoring exercise.
Historical 26 current and 19 sanitized historical review items remain pending;
no new UNRESOLVED cases appeared in this tiny preflight. Genuine human review is
still absent, so full semantic acceptance remains unavailable. Hard deterministic
failures cannot be upgraded by prose review. Primary strict unresolved=0 and
asymmetric sensitivity are unchanged; companion human results remain separate.

## Git, CI, validation and acceptance limits

Expected starting HEAD `585d126` was confirmed. Stage 6B.1 and Stage 6B.2 were
already pushed; neither was recombined with unfinished work. Stage 6C alone is
committed/pushed as `d39a71d599fb5850574d0319585f1d0996d6d9b0`; origin master
matches. Hosted [CI run 48041085738](https://github.com/pratik-tarmale/switchboard/actions/runs/48041085738)
passed Ubuntu job 147390278421 and Windows job 147390278795 at that exact hash.
Hosted CI covers the Stage 6C candidate, not uncommitted Stage 6D.0 helpers.
The hosted workflow runs locked sync, Ruff, strict mypy, offline tests and
evidence/secret checks; additional historical/freeze checks are recorded locally.

Final local gate outputs are preserved in `bench/results/stage6d0/final_quality_gates.json`.
Required commands: locked offline sync; no-cache Ruff lint/format; strict
nonincremental mypy for src/bench and the preparation/recompute/D0 helpers;
pytest without cache; historical 6B, 6B.1, 6B.2 recomputation; current v4 historical
reproduction and 100-artifact freeze verification; dataset validation; preserved
evidence verification and credential-pattern scan; independent live-dev scoring/
measurement reproduction; git diff --check. Final counts are recorded below after
the actual gate run. Secret scanning is the repository's narrow pattern scan,
not a guarantee against all credential types.

Historical v4 scoring remains Stage 6B **20 PASS / 41 FAIL / 2 UNRESOLVED of 63**,
Stage 6B.1 **66 / 50 / 4 of 120**, Stage 6B.2 **70 / 38 / 12 of 120**.
Original version-specific historical scorers reproduce separately. Negative E/F
findings are untouched, including B 9/12, F 7/12, E 5/12 per regime in Stage 6B.2.

Remaining limitations: no held-out measurements or final tag; genuine semantic
review missing; only two live development tasks and one hardware profile; no live
mid-generation server outage, actual low-resource denial or long-duration thermal
stress; limited power/calibration support and software transfer; no full-size
orchestration scaling measurement. Readiness is conditional on final human
acceptance of these limits and the proposed commit. P2, H4, deployment and author
mastery remain future obligations. No paid API, task-specific tuning, fabricated
annotations/measurements, historical overwrite or destructive Git operation occurred.

### Actual final gate results

All 15 final commands exited zero. **327 tests passed, 3 existing opt-in tests
skipped**; strict mypy passes **86 source files**, Ruff **189 formatted files**.
Locked offline sync, all three original historical recomputations, v4 historical
reproduction, dataset validation, 100-artifact freeze verification, evidence and
credential-pattern scan, independent current scoring/measurement reproduction,
working-tree diff check and CR-aware Stage 6C commit whitespace check all pass.
The final independent analysis is byte-identical to its first analysis; final
measurements are byte-identical to the expanded v3 offline summary. Reporting
revisions did not run further inference. Earlier summaries are retained.

Stage 6D.0 review set: this report, LEDGER append, two scripts, and new evidence
under bench/results/stage6d0. Frozen Stage 6C source/configuration files have no
working-tree differences. No Stage 6D.0 file is staged or committed. The proposed
bench-v1 commit remains **d39a71d599fb5850574d0319585f1d0996d6d9b0**.

A final portability check found that the auxiliary pre-freeze machine inventory
also listed **133 ignored one-byte OS lease sentinel files**. They contain no
experimental data, are not frozen dependencies and need not exist on a clone.
The separate `stage6c_portable_evidence_sha256.json` under Stage 6D.0 verifies
every committed Stage 6C evidence file byte-for-byte and distinguishes these
local sentinels. This inventory clarification leaves historical evidence and the
100-artifact execution freeze unchanged.
