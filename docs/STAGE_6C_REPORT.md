# Stage 6C report: final methodology and preregistration candidate

Date: 2026-12-08 (Asia/Calcutta). **Prepared for review; Stage 6C is uncommitted.**
No bench-v1 tag was created. No held-out inference or paid API was used. There
was no further scientific development tuning to reverse the accepted negative result.

## Repository handoff and Stage 6B.2 closure

Stage 6B.2 was audited against its 106-file manifest, all source/evidence checks
and the original specification. The handoff repeated all gates: 312 tests passed,
3 opt-in tests skipped. Its separate commit is
`585d12693dfcf7ad28ceb9963c86831ed286aec7`, pushed to origin master. Local HEAD
and remote master matched; Stage 6C changes have not been committed or pushed.

[Hosted CI run 48028567589](https://github.com/pratik-tarmale/switchboard/actions/runs/48028567589)
passed [Ubuntu](https://github.com/pratik-tarmale/switchboard/actions/runs/48028567589/job/147347385214)
and [Windows](https://github.com/pratik-tarmale/switchboard/actions/runs/48028567589/job/147347385698).
Those jobs validate the committed Stage 6B.2, not this uncommitted Stage 6C tree.
Raw CI/job/remote metadata and handoff gate output are in bench/results/stage6c.

Preserved development result: **B 9/12, F 7/12, E 5/12 per regime**;
120 total runs = **70 PASS / 38 FAIL / 12 UNRESOLVED**, zero infrastructure
failures. Original policies, failed attempts, calibration support failures and
negative findings remain intact. Historical report statuses describe their time
of capture; this report and the new ledger entry record the later commit/push.

Dataset: 120 tasks, 48 dev / 72 held-out, 24 held-out families. Manifest SHA-256
`834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212` is unchanged.
Static verification/planning uses hashes and opaque task IDs; no held-out label
or expected answer is an online feature or used to optimize the policy.

## Frozen methods and experimental matrix

[PREREGISTRATION.md](PREREGISTRATION.md),
[STATISTICAL_ANALYSIS_PLAN.md](STATISTICAL_ANALYSIS_PLAN.md) and
[BENCHMARK_PROTOCOL.md](BENCHMARK_PROTOCOL.md) define the candidate. The exact
v3 hypotheses and A1-A11 acceptance obligations are retained. H1 is confirmatory
on P1-A; P1-B is a declared secondary replication. H2/H3 and other secondary
comparisons have descriptive/mechanistic intervals, not substitute primary wins.
H4/learned routing and P2 hardware remain explicitly untested/deferred.

| Matrix component | Calculation | Planned executions |
|---|---|---:|
| Base A-F | 72 tasks x 6 strategies x 2 regimes x 3 repeats | 2,592 |
| E_noesc | 72 x 2 x 3 | 432 |
| E_minus_residency | 72 x 2 x 3 | 432 |
| E_minus_budget (router constraints only) | 72 x 2 x 3 | 432 |
| E_keepalive0 and F_keepalive0 | 72 x 2 variants x 2 regimes x 3 repeats | 864 |
| Total | 11 variants, 432 executions each | **4,752** |

The proposed 864 figure counts base task/strategy/regime cells. The specification
requires three timing repeats, making 2,592 base executions. Extras are declared
separately and all eleven variants are counterbalanced in common task blocks.
No unspecified exploratory run or new checkpoint-fault supplement is hidden in
these totals. Existing controlled development checkpoint evidence is secondary,
not new confirmatory held-out evidence.

Use the same 188-episode, 41-family Stage 6B.1 calibration in E/E_noesc/F,
byte-preserved as calibration.json (SHA-256
`f702a360c88151607646fc41d6c12b555d6abb8d0b87516c315ba5462d05aaa4`). No new
calibration episodes. Primary routing remains beta_or_large_fallback, z=0,
threshold .80, explicit prompt-only structural fallback. Out-of-support quality
remains unknown, not invented/extrapolated. Evidence/schema/output/context limits,
strict validators, hard budgets and ResourceGuard remain active. F's causal
future-step approximations cannot know E's later upstream results; their shared
uncertainty rules do not create identical information or joint guarantees.

Pinned model tags/digests, BM25 top_k=4, context 2048, output cap 192, 256/64
packing reserves, temperature 0, seed 42, timeouts, budgets and resource thresholds
are explicit in experiment.json. Cold starts apply uniformly. Primary keep_alive
is 5m; keep_alive=0 controls are separately named and not pooled. Task-order seed
is 20261208; model seed stays 42 over repeats. Variant rotation across 432 blocks
balances positions to within one occurrence. There is no task-specific model routing.

Read-only preflight: RTX 4060 Laptop GPU, driver 617.71, 8188 MiB VRAM; Python
3.12.16; **Ollama 0.40.21 versus Stage 0's 0.40.19**. No reprofile or retuning was
run. This software transfer adds timing/calibration uncertainty. The controller
checks the frozen identity and pauses before starting a cell on mismatch. Both
regimes are one physical P1 profile, not two hardware profiles.

## Statistical and semantic scoring decisions

Primary correctness is strict binary v4: preserved v3 plus named verification of
all passage/query calculation operands. A right capped total with a wrong query
count cannot pass. Frozen ground truth and historical evaluators were not edited.
All 32 existing fixtures retain their labels, and v4 independently reproduces:

| Evidence | Runs | PASS | UNRESOLVED |
|---|---:|---:|---:|
| Stage 6B | 63 | 20 | 2 |
| Stage 6B.1 | 120 | 66 | 4 |
| Stage 6B.2 | 120 | 70 | 12 |

The strict scorer changes zero historical verdicts. A synthetic wrong-input/
right-total regression demonstrates the general gap it closes. The only runtime
type extension is the explicit benchmark_frozen corpus kind; existing validation
and the old dev-only adapter remain intact. Stage 6B.2 source-integrity checking
now resolves evolved sources against the preserved measured commit (including
captured line endings), while raw-to-score/metric parity remains exact.

UNRESOLVED/failures/missing cells count zero. Report unresolved upper and paired
asymmetric sensitivity bounds; do not fabricate human scores. The primary effect
is E minus F, margin **-0.03**. Average repeats per task, resample whole families
with all paired tasks/repeats, **10,000 draws**, seed 20261209. Report two-sided
95% latency intervals and one-sided 95% quality lower bounds. A degenerate
bootstrap uses a conservative bounded-difference safeguard; an all-agree sample
cannot establish zero uncertainty. Task bootstrap is a diagnostic only.

With 72 tasks/24 families, 3-point NI may be underpowered. Even zero losses give
illustrative one-sided loss bounds around 4.08% at independent N=72 or 11.73%
at N=24; at least 99 independent zero-loss trials are needed for that bound below
3%. power_scenarios.json contains explicitly hypothetical planning scenarios,
not measured model success probabilities. No sample-size change is triggered by
unfavorable results. Report failed/inconclusive primary results without changing
endpoints, margins or hypotheses.

Coverage, selective risk, categories/difficulty, p50/p95, matched-correct answer
latency, usage/tokens, switching/routing/guard overhead, prediction errors and
fixed break-even diagnostics are specified separately. Incorrect early halts are
not successful savings. Infrastructure failures stay in denominators. Missing
wall receives an explicitly imputed budget cost for penalized diagnostics, never
a fabricated measurement; missing latency blocks a primary savings claim.

## Orchestration and review readiness

The new controller has an annotated-tag/HEAD/hash gate before held-out activation;
stable content-addressed IDs; durable per-attempt request/result and checkpoint
telemetry; SQLite WAL/FULL progress; atomic/fsynced final records; an OS-backed
batch lease; model/hardware/config/dataset checks; and preflight/postflight cleanup.

Completed records cannot rerun. A crash-window final file is adopted without
execution. Uncertain started calls require explicit interruption sealing; only
unstarted cells continue. Torn event bytes and partial outputs are preserved,
linked and never silently overwritten. Progress can be reconstructed from portable
records/events without ignored SQLite files. Resource pressure before start leaves
pending cells; after-start failures remain primary observations. No hidden retries
or selective reruns are allowed.

Development-only dry run: **132 simulated cells**, W1/W2, both regimes, all eleven
variants and three repeats. It is not performance evidence. A second invocation
reported **0 new / 132 already complete**, with identical per-run event files.
Independent recomputation and review export succeeded. The export has **44 mock
review items**, blank annotations only, for pipeline verification; do not distribute
these as genuine benchmark judgments. Original 26 current/19 sanitized historical
review items remain pending. Real annotations and measured human agreement: **0 /
undefined**. No fabricated inter-annotator agreement.

Ten new regressions cover ordering, absent-tag rejection before activation,
result/tamper identity, interruption/torn tails, clean-clone progress reconstruction,
durable attempts/no duplication, annotation provenance, strict operand binding,
degenerate cluster uncertainty and escalation prediction double-count prevention.
Preparation failures and candidate revisions are retained. The initial order
serialization/type issues were corrected before any held-out run. The small
post-hoc diagnostic correction did not change model routing or raw mock records;
both analysis versions remain preserved.

## Artifacts and remaining review conditions

- docs/PREREGISTRATION.md; STATISTICAL_ANALYSIS_PLAN.md; BENCHMARK_PROTOCOL.md.
- docs/BENCHMARK_REPRODUCE.md and BLINDED_REVIEW_INSTRUCTIONS.md.
- docs/adr/0029-final-methodology-and-preregistration.md.
- bench/configs/bench_v1/experiment.json, runs.jsonl, calibration.json,
  power_scenarios.json, tag_candidate.json and freeze_manifest.json.
- bench/protocol/, bench/runner/run_benchmark_v1.py, independent recomputation,
  verifier, tests and durable development dry-run evidence.

The review freeze covers **80 artifacts**. Freeze-manifest SHA-256:
`84d5f2ed94800907450b7bae2d8b97a870cf7fa6a0cfe857aafbc674fa6bab56`.
Raw frozen artifacts use preserved bytes; Python source hashes canonicalize LF.
The Stage 6C evidence manifest covers reports, ledger, dry-run artifacts and gate
outputs separately, avoiding a circular report/hash dependency.

Remaining conditions: explicit author review/acceptance; genuine semantic review
or its declared conservative limitations; known structural calibration gaps and
software transfer uncertainty; limited statistical power; no new Linux clean-clone
or held-out live validation of this uncommitted controller. P2, H4, deployment and
other later project obligations are not falsely marked complete. A scientifically
valid negative result is acceptable. The candidate tag contents are prepared,
**but bench-v1 remains absent**. Stage 6C is not committed/pushed.

## Final quality gates

**322 passed, 3 existing opt-in skips**; strict mypy passes **84 source files**;
Ruff confirms **184 formatted files**. All requested gates pass. Full command,
stdout/stderr, exit code and timings are in quality_gates_v2.json; the earlier
321-test run is preserved in quality_gates.json. Hosted green covers Stage 6B.2
only; current Stage 6C validation is local Windows.

| Gate | Result |
|---|---|
| `uv sync --locked --offline` | PASS |
| `uv run ruff check --no-cache .` | PASS |
| `uv run ruff format --check --no-cache .` | PASS |
| `uv run mypy --strict --no-incremental --cache-dir .tmp/mypy-6c-final-v2 --explicit-package-bases src bench scripts/prepare_stage6c.py scripts/recompute_benchmark_v1.py scripts/verify_stage6c.py scripts/recompute_stage6b2.py` | PASS |
| `uv run pytest -p no:cacheprovider -q -rs --basetemp .tmp/pytest-6c-final-v2` | PASS |
| `uv run python scripts/recompute_stage6b.py` | PASS |
| `uv run python scripts/recompute_stage6b1.py` | PASS |
| `uv run python scripts/recompute_stage6b2.py` | PASS |
| `uv run python scripts/validate_dataset.py` | PASS |
| `uv run python scripts/verify_stage6c.py` | PASS |
| `uv run python scripts/verify_evidence.py` | PASS |
| `git diff --check` | PASS |

Reproduction: follow BENCHMARK_REPRODUCE.md. Planning/default and mock-dev commands
perform no held-out inference. The explicit held-out command is future-only and
fails without the reviewed annotated tag. Review this candidate before considering
that tag; do not run another exploratory routing experiment to seek a favorable
answer.

## Stage 6D.0 independent pre-freeze audit addendum

The originally accepted 80-artifact candidate and its 300-file evidence manifest
were verified byte-for-byte before any audit repair. Their complete source/evidence
snapshot is preserved under pre_freeze_audit. The final Stage 6C commit includes
readiness-only repairs: dependency lock/import inventory closure, explicit live
versus simulated interruption provenance, safe between-cell batch stops, actual
request-setting checks and confirmatory scope restricted to P1-A E/F. Routing,
generation values, calibration, evaluator criteria, task order and all 4,752 run
identities remain unchanged. The expanded freeze supersedes the 80-artifact
candidate; final counts, digests and gates are recorded in the audit evidence.
These repairs do not seek to reverse the negative development findings.

The audited closure has **327 passed, 3 existing opt-in skips**, strict mypy
84 source files, and all local gates passing. The final dependency-complete
freeze contains **100 artifacts**, SHA-256
`3cb6b40b078ba3b20a31ad308df45a111128331d0fbf178e89eb3bd253d22dbf`.
See `pre_freeze_audit/quality_gates_final.json`; the preceding whitespace-check
failure and every earlier candidate remain preserved. Stage 6D.0 will record
the subsequently authorized Stage 6C commit, remote equality and hosted CI.
