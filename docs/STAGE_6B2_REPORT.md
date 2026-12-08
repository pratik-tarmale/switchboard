# Stage 6B.2 recovery report

Date: 2026-12-08 (Asia/Calcutta). Stage 6B.2 remains **uncommitted for review**.
This is a bounded development result; final semantic acceptance remains pending human review.
No held-out inference, paid API, preregistration document, freeze tag, or Stage 6B.2 push was performed.

## Recovered repository state

- HEAD and live remote master: `a2c8bfe94206798ef593b2b5ea6fdd1e2e42b3b3` (Stage 6B.1).
- Previous Stage 6B: `02677509469f80be1ab311de7ff8022b8d48db0a`.
- Stage 6B.1 is already pushed. No additional commit/push was necessary. Its report/ADR/ledger's historical “uncommitted” descriptions are stale status text, not the actual Git state.
- Hosted [CI run 48016008832](https://github.com/pratik-tarmale/switchboard/actions/runs/48016008832) completed successfully for [Ubuntu](https://github.com/pratik-tarmale/switchboard/actions/runs/48016008832/job/147305108849) and [Windows](https://github.com/pratik-tarmale/switchboard/actions/runs/48016008832/job/147305109308). These jobs cover Stage 6B.1, not the uncommitted Stage 6B.2 work.
- Original Stage 6B.1 source independently passes **305 tests, 3 opt-in skips**. Historical raw recomputation confirms **120 matched runs, 188 calibration episodes, 41 calibration families, 19 worksheet items**, and zero held-out inference.
- The frozen dataset remains 120 tasks: 48 dev / 72 held-out. Manifest SHA-256: `834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212`.
- Authoritative specification SHA-256: `17720cc2e2f094f0ca7db9cf22646ada66e4472b319c862040412751274ee777`. Sections 5–8, accepted recovery/scoring ADRs 0021/0026/0027, the semantic rubric, original reports and ledger informed this audit.
- Recovery found only Ollama app PID 26192 and Ollama serve PID 13800, no active Python experiment, and `/api/ps` empty. No existing Stage 6B.2 raw/partial experiment was found in results or repository temp inventory. Existing older failed/partial evidence remains intact.
- Preserved the interrupted tracked diff in `bench/results/stage6b2/recovery/antigravity_partial.patch` and its untracked routing test separately. An initial 145-file evidence/dataset digest inventory is checked during every current recomputation.

## Partial implementation audit and corrective work

| Area | Recovered state and resolution |
|---|---|
| Historical evaluator versions | Partial v1/v2 dispatch and 24-fixture reproduction worked. Added strict typing annotations; retained v1's historical false positive and v2's 32-fixture behavior. Historical scripts reproduce exact stored records and summaries. |
| Calibration fallback | Partial code enabled support extension by default. Changed it to an explicit opt-in, shared identically by E, E_noesc and F. Default policies retain observed-support behavior. |
| F future prompts | Partial step-specific preview was causal, but its claim to be a bound was too strong. Documentation now calls it an output-cap approximation, clipped to the context envelope. It never reads future model output. |
| W1 runtime | Retained general session/count/rate aliases and comma-role parsing fix. Added rejection of conflicting aliases; missing parameters still fail without defaults. Source `90%` requires percentage value `90`, not `0.90`; no silent rescaling. |
| Numerical attribution | v2 used substring aliases and could accept a missing parameter because its number appeared elsewhere. Explicit `stage6b2_eval_v3` binds full W1 parameter-slot names, rejects absent/conflicting slots, and keeps v1/v2 selectable. The API default remains v2 for historical caller compatibility; this panel explicitly uses v3. Ground truth was never edited. |
| Tests and gates | Interrupted tree passed 309 tests, 3 skips, but had lint/format defects. Added three general scoring/parameter/adjudication regressions, expanded fairness guards and corrected degenerate-kappa expectations. Strict benchmark typing uncovered 28 errors across the partial evaluator and older runners; minimal type declarations and safe optional residency handling fix them. CI now checks benchmark packages too. |
| Human review | Added JSONL import, consistency checks, independent-reviewer deduplication and conflict handling. Kappa with degenerate marginals is undefined (`null`), rather than an invented 1. New blinded exports omit potentially revealing terminal reasons. |
| Experiment/reporting | No completed 6B.2 runner, report or raw experiment existed. Added one guarded panel runner, independent recomputation, immutable pre-experiment criteria, source hashes, raw flush/fsync, matched-pair analysis and this report. |

No validators, resource thresholds, retry limits, frozen truth or model allowlists were weakened.

## Fairness and historical scoring

Historical source snapshots were extracted from the original commits and scored independently of the working evaluator. Git archive line-ending conversion initially changed hashed text representations; the original captured LF/CRLF bytes were reconstructed **only in temporary snapshots**, with normalized content equality verified. Nested snapshot Git discovery initially broke the exposure rebuild test; explicit read-only Git metadata/work-tree settings resolved it. All attempts and corrections are retained under `recovery/historical_commit_reproduction*.json`. No historical file was overwritten. Newly created 6B.2 evidence uses `-text` attributes to preserve its captured bytes.

Exact historical reproduction passes: Stage 6B v1 (24 fixtures / 63 runs), and Stage 6B.1 v2 (32 fixtures, 63 rescored old runs, 188 episodes, 120 new runs). The current v3 also classifies all 32 existing fixtures as labeled, preserving two UNRESOLVED fixtures. Additional slot-binding regressions are separate unit tests, not inflated confusion-matrix observations.

Offline historical transcript replay (`recovery/historical_support_replay.json`, source saved beside it) diagnoses the original asymmetry without inference. E/E_noesc each exceeded the QA prompt maximum on two tasks (1142 and 1136 vs 1130 tokens). F had unsupported future-step features on 10/12 tasks per regime; all ten exceeded prompt support and three W1 plans also exceeded draft evidence support (4 passages vs 2). Thus the old report's prompt-only diagnosis was incomplete. Replay terminal agreement was 70/72 adaptive records; mocked timing/residency diverged on the chemistry E escalation in each regime. These replay records are scope diagnostics, not new measurements or exact execution reproduction; the original scorers independently reproduce all original verdicts.

The extension permits LARGE fallback beyond observed prompt length only when step kind, complexity, evidence count, output cap and schema size have structural LARGE calibration support. Missing probabilities remain `mean=null`, interval `[0,1]`, `n=0`. This is an explicit policy action without a calibrated quality guarantee. Strict abstaining modes remain strict. RoutingFeatures enforces prompt+output+reserve <=2048, while actual context packing and ResourceGuard still execute. Shared Wilson/Beta assumptions and `z=0` are unchanged; F uses an assumption-free whole-plan union bound, E local step scores. Neither is a joint confidence guarantee. Formal request-level and per-step eligibility thresholds are different decision units, so matched end-to-end quality is assessed empirically.

F cannot know later selected citations, generated JSON or calculator output at its initial commitment. Some conservative four-passage draft previews therefore remain outside two-passage calibration. These are preserved abstentions, not a license to invent support. Original strict policies, F's 10/12 historical abstentions, and SMALL draft calibration's 0/16 successes remain preserved negative findings.

## Sole final development panel

Acceptance criteria and 61 runtime/evaluator/runner source hashes were written before the first inference in `pre_experiment_criteria.json`; the verifier checks those sources have not changed. Twelve existing dev tasks × B/D/E/E_noesc/F × P1-A/P1-B = 120 planned cells, one repeat. No cells were rerun for favorable outcomes. All raw records are in `live_dev_runs.jsonl`; setup and cleanup are retained.

Each run starts with both approved models unloaded. Cold loads count in request wall time; setup unload time is recorded separately. Strategy order rotates by task index, P1-A precedes P1-B. This removes inherited warmth between strategies, but differs from 6B.1's timing protocol: absolute before/after latency is not a controlled treatment effect. Calibration counts are reused, not recollected or augmented. Prompt wording changed since calibration, adding transfer uncertainty. All strategies share queries, corpus hashes, plan hashes, top_k=4, validators and output caps; only routing policies and residency regimes differ.

Both regimes use the same Windows P1 host (16,890,322,944 RAM bytes; 8,188 MiB
VRAM), not two hardware profiles. Actual model tags are
`qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:7b-instruct-q4_K_M`; the source-hashed
configuration pins their approved identities. Postflight approved residency is
empty, VRAM use is 183 MiB, and available RAM is 5,279,567,872 bytes. Full before/
after snapshots and both regime cleanup observations are in `resources.json`.


Observed batch: **120 runs: 70 PASS, 38 FAIL, 12 UNRESOLVED**, strict accuracy 0.5833; infrastructure failures 0. UNRESOLVED counts as incorrect for strict accuracy.

The negative finding is consistent across both regimes: E scores 5/12, F 7/12,
and B 9/12. F exceeds E by 2/12 (16.67 percentage points), while E is also slower
in aggregate. On the three tasks both E and F answer correctly, their mean walls
are 10,771.7 vs 9,362.5 ms in P1-A and 11,235.5 vs 11,152.4 ms in P1-B.
This small conditioned sample does not establish non-inferiority or general superiority.
For B versus F, five tasks are correctly answered by both: means are 10,145.9 /
9,495.2 ms in P1-A and 11,023.4 / 11,290.2 ms in P1-B, respectively. The direction
changes across regimes on this small subset; there is no robust savings claim.
E uses four SMALL and thirteen LARGE calls per regime; E_noesc and F collapse to
LARGE-only execution. P1-A incurs four E evictions and eleven D evictions; P1-B
incurs none. No experiment was repeated to change these results.

E/E_noesc each retain two calibration-related abstentions per regime, on
`smoke_w1_tuition_refund` and `task_003_2`; F retains three, adding the correctly
abstaining missing-evidence task `task_003_1`. These are draft evidence-count
support failures, not residual prompt-length extrapolation. Full panel calibration
coverage therefore remains unmet for E/E_noesc as well as F.

The largest observed request is P1-B:B on `task_003_2`: 50,589.081 ms. Its first
extraction records 47,133.322 ms of Ollama load time (49,160.717 ms step duration).
It remains in every applicable aggregate. A single timing repeat cannot separate
run-to-run load variability from regime effects; it was not rerun or discarded.

An additional independent audit checks **every** named calculation operand,
including query counts and amounts that a capped final total could otherwise hide.
All 18 answered W1 runs in this panel match their operands; so do all four Stage 6B
and sixteen Stage 6B.1 answered W1 runs. This audit is recomputed from raw records
by the current script; frozen labels are unchanged.


### Strict correctness, coverage and latency

All denominators are 12 runs per row; risk denominator is the ANSWER count. Latencies are milliseconds.

| Cell | PASS/FAIL/UNRES | ANSWER n (coverage) | Selective risk | Calibration abstentions | All mean / p50 / p95 |
|---|---|---|---|---:|---|
| P1-A:B | 9/2/1 | 8 (0.667) | 0.125 | 0 | 8737.5 / 8812.7 / 13503.4 |
| P1-A:D | 7/3/2 | 9 (0.750) | 0.444 | 0 | 11124.5 / 10636.4 / 21528.5 |
| P1-A:E | 5/6/1 | 6 (0.500) | 0.500 | 2 | 9009.6 / 9323.1 / 13381.6 |
| P1-A:E_noesc | 7/4/1 | 6 (0.500) | 0.167 | 2 | 8110.4 / 8432.0 / 11810.7 |
| P1-A:F | 7/4/1 | 6 (0.500) | 0.167 | 3 | 6349.6 / 8697.8 / 11439.0 |
| P1-B:B | 9/2/1 | 8 (0.667) | 0.125 | 0 | 13172.7 / 10509.0 / 30691.2 |
| P1-B:D | 7/3/2 | 9 (0.750) | 0.444 | 0 | 11063.1 / 11687.7 / 18415.8 |
| P1-B:E | 5/6/1 | 6 (0.500) | 0.500 | 2 | 9972.4 / 11113.5 / 13368.0 |
| P1-B:E_noesc | 7/4/1 | 6 (0.500) | 0.167 | 2 | 9609.8 / 10183.0 / 13969.8 |
| P1-B:F | 7/4/1 | 6 (0.500) | 0.167 | 3 | 7567.5 / 10395.8 / 12763.5 |

### Usage, residency and routing overhead

Calls count actual recorded model attempts, including failed validations. Routing plans and escalation counters are separate in summary.json.

| Cell | SMALL / LARGE calls | Prompt / generation tokens | Cold loads / evictions | Escalations | Routing total ms | Prompt-OOS fallback selections |
|---|---|---|---|---:|---:|---:|
| P1-A:B | 0 / 19 | 14672 / 1363 | 11 / 0 | 0 | 0.060 | 0 |
| P1-A:D | 20 / 9 | 23341 / 3609 | 22 / 11 | 9 | 0.095 | 0 |
| P1-A:E | 4 / 13 | 12987 / 1555 | 15 / 4 | 0 | 29.223 | 4 |
| P1-A:E_noesc | 0 / 17 | 12889 / 1227 | 11 / 0 | 0 | 24.248 | 4 |
| P1-A:F | 0 / 14 | 10325 / 1087 | 8 / 0 | 0 | 14.625 | 2 |
| P1-B:B | 0 / 19 | 14672 / 1367 | 11 / 0 | 0 | 0.068 | 0 |
| P1-B:D | 20 / 9 | 23341 / 3606 | 18 / 0 | 9 | 0.118 | 0 |
| P1-B:E | 4 / 13 | 12987 / 1559 | 15 / 0 | 0 | 28.129 | 4 |
| P1-B:E_noesc | 0 / 17 | 12886 / 1227 | 11 / 0 | 0 | 37.307 | 4 |
| P1-B:F | 0 / 14 | 10325 / 1087 | 8 / 0 | 0 | 20.871 | 2 |

### Paired correctness differences

Every row has 12 task pairs. Counts are both pass / left only / right only / neither. Delta is right minus left, in percentage points. CIs estimate equal-weight family means, not the task-weighted delta, using 10,000 family bootstrap resamples (seed 628). With eight clusters these are exploratory, not confirmatory non-inferiority tests.

| Pair | Counts | Task delta pp | Family delta pp [95% CI] |
|---|---|---:|---|
| P1-A:B_vs_D | 7 / 2 / 0 / 3 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-A:B_vs_E | 5 / 4 / 0 / 3 | -33.33 | -20.83 [-39.58, -6.25] |
| P1-A:B_vs_E_noesc | 7 / 2 / 0 / 3 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-A:B_vs_F | 7 / 2 / 0 / 3 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-A:D_vs_E | 4 / 3 / 1 / 4 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-A:D_vs_E_noesc | 5 / 2 / 2 / 3 | +0.00 | +0.00 [-18.75, +18.75] |
| P1-A:D_vs_F | 5 / 2 / 2 / 3 | +0.00 | +0.00 [-18.75, +18.75] |
| P1-A:E_noesc_vs_F | 7 / 0 / 0 / 5 | +0.00 | +0.00 [+0.00, +0.00] |
| P1-A:E_vs_E_noesc | 5 / 0 / 2 / 5 | +16.67 | +10.42 [+0.00, +25.00] |
| P1-A:E_vs_F | 5 / 0 / 2 / 5 | +16.67 | +10.42 [+0.00, +25.00] |
| P1-B:B_vs_D | 7 / 2 / 0 / 3 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-B:B_vs_E | 5 / 4 / 0 / 3 | -33.33 | -20.83 [-39.58, -6.25] |
| P1-B:B_vs_E_noesc | 7 / 2 / 0 / 3 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-B:B_vs_F | 7 / 2 / 0 / 3 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-B:D_vs_E | 4 / 3 / 1 / 4 | -16.67 | -10.42 [-25.00, +0.00] |
| P1-B:D_vs_E_noesc | 5 / 2 / 2 / 3 | +0.00 | +0.00 [-18.75, +18.75] |
| P1-B:D_vs_F | 5 / 2 / 2 / 3 | +0.00 | +0.00 [-18.75, +18.75] |
| P1-B:E_noesc_vs_F | 7 / 0 / 0 / 5 | +0.00 | +0.00 [+0.00, +0.00] |
| P1-B:E_vs_E_noesc | 5 / 0 / 2 / 5 | +16.67 | +10.42 [+0.00, +25.00] |
| P1-B:E_vs_F | 5 / 0 / 2 / 5 | +16.67 | +10.42 [+0.00, +25.00] |

### Matched-correct-task latency and genuine savings

Both-correct rows include correct ABSTAIN/REFUSE; the ANSWER-only column excludes those cheap terminal decisions. These conditioned subsets can have selection bias and do not establish population-wide equal quality. No overall speed claim is based on terminating early. All values are mean wall milliseconds.

| Pair | Both-correct n: left / right | Both-correct ANSWER n: left / right |
|---|---|---|
| P1-A:B_vs_E | 5: 7602.2 / 7736.1 | 3: 10547.2 / 10771.7 |
| P1-A:B_vs_E_noesc | 7: 8157.0 / 7712.5 | 5: 10145.9 / 9517.7 |
| P1-A:D_vs_E | 4: 6895.5 / 6629.9 | 2: 8643.7 / 10077.2 |
| P1-A:D_vs_E_noesc | 5: 6716.6 / 6751.6 | 3: 7762.8 / 9119.8 |
| P1-A:E_noesc_vs_F | 7: 7712.5 / 6782.7 | 5: 9517.7 / 9495.2 |
| P1-A:E_vs_F | 5: 7736.1 / 5618.0 | 3: 10771.7 / 9362.5 |
| P1-B:B_vs_E | 5: 8262.1 / 8368.1 | 3: 11366.3 / 11235.5 |
| P1-B:B_vs_E_noesc | 7: 8904.1 / 8722.5 | 5: 11023.4 / 10873.2 |
| P1-B:D_vs_E | 4: 8255.4 / 7590.3 | 2: 11649.2 / 11113.5 |
| P1-B:D_vs_E_noesc | 5: 7875.3 / 7975.7 | 3: 9884.4 / 11062.4 |
| P1-B:E_noesc_vs_F | 7: 8722.5 / 8064.8 | 5: 10873.2 / 11290.2 |
| P1-B:E_vs_F | 5: 8368.1 / 6691.9 | 3: 11235.5 / 11152.4 |

Overall latency includes failures and non-answers. See each cell’s latency_by_outcome, early_termination_count and per-pair task lists in summary.json. Inference executor time, measured Ollama load time, usage and tokens are reported independently. F’s near-zero calibration halts avoid computation and coverage together; they are not evidence of more efficient successful answering. Genuine computational savings require fewer/faster actual calls or fewer swaps on the same correctly answered tasks.


### Prediction error

Errors are actual minus predicted milliseconds; MAE/RMSE are over selected decisions. E predicts step paths (including expected escalation); F predicts the full LLM plan. Actual step duration includes validation and other unmodelled overhead. Aborted F plans are retained and distinguished; complete-plan F MAE is reported separately in JSON. Predictions use output caps and Stage 0 rates, and are not measurements or deadline guarantees.

| Cell | Prediction n | Bias ms | MAE ms | RMSE ms |
|---|---:|---:|---:|---:|
| P1-A:B | 0 | undefined | undefined | undefined |
| P1-A:D | 0 | undefined | undefined | undefined |
| P1-A:E | 17 | -1561.5 | 1795.7 | 2109.3 |
| P1-A:E_noesc | 17 | -1328.6 | 1471.1 | 1629.3 |
| P1-A:F | 8 | -3280.0 | 3280.0 | 3537.9 |
| P1-B:B | 0 | undefined | undefined | undefined |
| P1-B:D | 0 | undefined | undefined | undefined |
| P1-B:E | 17 | -759.8 | 1671.0 | 2034.3 |
| P1-B:E_noesc | 17 | -270.3 | 1288.4 | 1731.3 |
| P1-B:F | 8 | -1453.6 | 1622.9 | 1795.7 |

## Dependence, human adjudication and acceptance limits

The 12 tasks represent 8 families and 8 template lineages: three tasks share legacy_smoke_bundle, two share family_003, and two share family_004. Both regimes reuse the same tasks; 120 runs are not 120 independent tasks. Six panel tasks overlap calibration. Calibration has 41 families but 25 lineages, including nine attendance and nine refund variants. Counts and Wilson/Beta uncertainty therefore do not imply independent semantic evidence. No D8 non-inferiority or adaptive-superiority claim is made.

The preserved worksheet audit found routing-policy clues in terminal reasons in 5/14 Stage 6B and 4/19 Stage 6B.1 items. Originals remain unchanged. Sanitized copies of all 19 old items are in recovered_stage6b1_worksheets; current unresolved cases plus a systematic sample are in adjudication_worksheets. Reviewer files contain authorized passages and outputs, with private keys in separate files. Distribute reviewer files without the private keys.

New worksheet items: 26. All old and new templates remain blank. Completed human annotations: 0; dual-human items: 0; agreement/kappa: undefined. Import/reconciliation is tested only with explicitly synthetic unit records. UNRESOLVED cases remain unresolved. Genuine independent primary reviews and, where needed, a third adjudicator are still required.

Current v3 rescoring of preserved stage6b: {'fail_count': 41, 'infra_failure_count': 0, 'pass_count': 20, 'strict_accuracy': 0.31746, 'total_runs': 63, 'unresolved_count': 2, 'upper_bound_if_unresolved_pass': 0.349206}; changed verdict/failure-mode records versus v2: 0. Full changes, including mode-only changes, are in summary.json. Historical v1/v2 outputs remain unchanged.

Current v3 rescoring of preserved stage6b1: {'fail_count': 50, 'infra_failure_count': 0, 'pass_count': 66, 'strict_accuracy': 0.55, 'total_runs': 120, 'unresolved_count': 4, 'upper_bound_if_unresolved_pass': 0.583333}; changed verdict/failure-mode records versus v2: 0. Full changes, including mode-only changes, are in summary.json. Historical v1/v2 outputs remain unchanged.


Acceptance status:

- Recovered Git/CI state, frozen-byte preservation, historical scoring, guarded causal routing, all 120 matched cells and raw-to-summary recomputation are verifiable.

- Full development structural calibration coverage remains unmet for some E/E_noesc actual drafts and F future drafts. The prompt-only extension deliberately does not bypass those evidence-count limits. Calibration/coverage and task correctness failures are retained.

- Human semantic acceptance remains unmet; no human score or inter-annotator agreement was invented.

- One timing repeat was authorized for this bounded panel; the specification’s three-repeat confirmatory study, preregistration, held-out execution and statistical power are deferred.

- Current Stage 6B.2 has local Windows gates only. Hosted Linux/Windows green applies to the pushed Stage 6B.1 commit; Stage 6B.2 is uncommitted and has no hosted run.

- A scientifically valid negative routing result does not fail acceptance merely because adaptive methods lack superiority. Remaining coverage, adjudication and confirmatory requirements are separate limitations.


## Final verification and reproduction

Gate stdout/stderr, commands, timestamps and return codes are preserved in quality_gates.json. Fresh workspace-local temp/cache paths avoid sandbox failures from inaccessible global uv/pytest directories.

Final full suite: **312 passed, 3 opt-in skips** (30.53 s). Strict mypy passes 71
source files including runtime, benchmark packages and the current recomputation
script; Ruff reports 162 formatted files. The 0.001 ms rounding discrepancy between
the production naive mean and independent compensated mean is checked at the
declared reporting resolution (absolute tolerance 0.000501 ms); no correctness
comparison or ground-truth criterion was loosened. Follow-up checks of the added
full-operand audit are recorded in `quality_gates_analysis_followup.json`.

| Command | Result |
|---|---|
| `uv sync --locked --offline` | PASS |
| `uv run ruff check --no-cache .` | PASS |
| `uv run ruff format --check --no-cache .` | PASS |
| `uv run mypy --strict --no-incremental --cache-dir .tmp/mypy-6b2-final --explicit-package-bases src bench scripts/recompute_stage6b2.py` | PASS |
| `uv run pytest -p no:cacheprovider -q -rs --basetemp .tmp/pytest-6b2-final` | PASS |
| `uv run python scripts/recompute_stage6b.py` | PASS |
| `uv run python scripts/recompute_stage6b1.py` | PASS |
| `uv run python scripts/recompute_stage6b2.py` | PASS |
| `uv run python scripts/validate_dataset.py` | PASS |
| `uv run python scripts/verify_evidence.py` | PASS |
| `git diff --check` | PASS |

Recompute current results without inference: `uv run python scripts/recompute_stage6b2.py`. It validates all 120 unique matched cells, source/evidence digests, identical inputs/plans/corpora, empty starting residency, telemetry-derived tokens/cold loads/evictions, versioned scoring, independent aggregate parity and worksheet blanks. Historical commands are `scripts/recompute_stage6b.py` and `scripts/recompute_stage6b1.py`. `--write` is for first creation only; it refuses existing output files. Do not rerun the live runner: its existing criteria file intentionally blocks a second invocation.

Raw panel SHA-256: `61b7fae1519d89519766733a9da306143033c516a4d5e80552411bffe6064e34`. Final artifact digests are in bench/results/stage6b2/SHA256SUMS.json. The measured source tree is identified by pre-experiment per-file hashes atop a2c8bfe, not by an invented Stage 6B.2 commit hash. Initial audit failures, corrected historical snapshot attempts, original partial patch, CI metadata and support/blinding diagnostics remain under recovery/.

Portability caveat: historical manifests and pre-experiment source hashes describe
captured raw bytes. Checkouts that convert LF/CRLF may need the documented captured-
representation reconstruction before hash checks. This audit verifies the current
Windows tree and temporary original-commit snapshots; it does not claim a new
Linux clean-clone experiment or that historical line-ending debt has disappeared.

