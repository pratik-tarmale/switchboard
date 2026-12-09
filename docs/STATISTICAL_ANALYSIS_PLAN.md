# Statistical analysis plan: bench-v1 review candidate

This plan is frozen before held-out inference. Authority is v3 Sections 1 and 8;
the machine configuration and source hashes determine implementation. There is
one primary regime (P1-A), one primary comparison (E minus F), one quality margin
(-0.03). P1-B and other comparisons cannot replace it after observing outcomes.

## Units and estimands

There are 72 held-out tasks, 24 source families, three tasks/family, and three
timing repeats per task/variant/regime. Repeats share task/family and seed and
are not independent samples. Compute correctness and mean wall time per task
over its three repeats, then the paired E-F task differences. The primary
estimand is the equal-task average of those differences. Families have equal
size here, so family and task means coincide; the implementation nevertheless
uses a ratio of summed task differences to sampled task counts when resampling
families, avoiding accidental estimand changes on unequal development groups.

Strict primary correctness: v4 PASS=1 and all other dispositions=0, including
UNRESOLVED, incorrect early abstention, refusal, schema/numeric/citation rejection,
timeout, resource failure, interruption and finalized missing cells. Ground truth
and deterministic failures are never relaxed to match outputs. Correct ABSTAIN
and REFUSE can pass their expected decisions, but are not correctly answered
generation tasks. Report their rationale and resource use separately.

Primary latency is measured wall around the workflow runner, including inference,
residency observation/load/unload, validation, tools, WAL checkpoints and durable
attempt/checkpoint logging. Corpus/router construction, setup unloading/preflight
and postflight are recorded separately. Also report runtime-only wall and total
batch wall so instrumentation/setup costs are visible. Include failed and
non-answer runs in overall latency; do not label incorrect early termination as
successful optimization.

## Paired bootstrap and decision rules

Use **10,000 resamples**, frozen RNG seed 20261209. Primary uncertainty resamples
24 whole families with replacement, preserving all tasks, both compared strategies
and all repeats within each draw. Use the same paired draws for quality, mean
wall, inference executor time and p95 differences. Do not independently resample
strategies or timing repeats. A paired-task bootstrap (72 task units) is reported
as a secondary independence-assuming diagnostic, never the headline interval.

Report percentile two-sided 95% intervals (2.5/97.5 percentiles); for quality
non-inferiority use the one-sided 95% lower bound (5th percentile). Declare
non-inferiority only if the lower bound is strictly above -0.03. A point estimate
inside the margin, overlap with zero, or no significant difference is insufficient.
The primary endpoint additionally needs the wall difference's upper 95% bound
below zero and no missing measured latency. Full H1 additionally needs both
inference-time and p95 upper bounds below zero. Otherwise report not established
or inconclusive. This intersection rule does not select favorable endpoints.

When all family quality means are identical, ordinary bootstrap resampling can
produce a misleading zero-width interval. Report that interval but cap the
decision lower bound by the independent-family bounded-difference Hoeffding
bound `mean_delta - sqrt(2*log(20)/G)` for differences in [-1,1]. This deliberately
conservative safeguard forbids claiming 3-point non-inferiority solely from an
all-agree bootstrap. Approximate bootstrap intervals with 24 clusters remain
limited even when nondegenerate; they are not finite-sample guarantees.

Secondary comparisons include E with A/B/C/D, E_noesc with F, E with its residency
and router-budget ablations, and E_keepalive0/F_keepalive0. Report effect sizes
and intervals by regime. They are prespecified descriptive/mechanistic analyses,
not additional family-wise-error-controlled confirmatory claims. No post-hoc
selection, threshold change, new subgroup hypothesis or p-value fishing. H4 and
P2 are untested/deferred, not favorable null results.

## Unresolved, human and missing-data sensitivity

For each strategy report strict accuracy and the upper bound obtained if all
UNRESOLVED cases pass. For paired quality report asymmetric extremes: unresolved/
missing E=0, unresolved/missing F=1, and the reverse. These are sensitivity bounds,
not human judgments or confidence intervals. Real dual-human adjudication is
reported separately with its original annotation files and hashes, independent
reviewer IDs, rubric and reconciliation status. Single reviews and conflicts do
not become resolved primary labels. No model-as-judge label is used.

Unstarted cells remain pending during a paused batch; no analysis is final while
pending unless the operator explicitly invokes `--finalize-missing` and records
the reason/cutoff. Every planned cell stays in the primary denominator. A lost
started cell is explicitly sealed INFRA_INTERRUPTED, not silently rerun. For
missing measured wall, assign the registered **120,000 ms budget cost** only to
the penalized analysis field, mark it imputed and show its count. It is not an
observed measurement or a guaranteed upper bound on a call. Report complete-case
paired latency diagnostics separately; missing wall blocks a primary savings
claim. Preserve known partial calls/tokens and flag unobservable telemetry rather
than treating unknown work as measured zero. No outlier exclusion or winsorization.

## Secondary metrics and dependence

For every regime/variant and category/difficulty stratum, report task/repeat/family
denominators, strict correctness, outcome counts, answer coverage, selective risk
(`incorrect ANSWER / ANSWER`, undefined with zero answers), calibration-related
abstentions, p50/p95 wall, actual model calls, prompt/generation tokens, cold loads,
evictions, escalation counts, resource/eviction/routing overhead and observed
residency. Report telemetry-missing counts and sampled resource peaks as sampled,
not continuous maxima. Stratification follows frozen source labels only, used
post hoc by the evaluator, never routing. Each category has 18 tasks/6 families;
subgroup uncertainty is weak. Do not pool regimes, variants or correlated repeats.

Matched-correct latency aligns task AND repeat and reports both-correct decisions
and both-correct ANSWER subsets with task lists. It is a conditioned diagnostic
with selection bias, not the primary estimand or a substitute for equal quality.
Savings attributed to fewer calls/swaps must be visible on those matched correct
tasks; aggregate early halts alone cannot establish computational savings.

Prediction errors compare selected pre-execution latency estimates with observed
LLM step paths (E) or the executed LLM plan (F). Include bias, MAE, denominators,
unexecuted-plan flags and out-of-support fallbacks. Unknown quality stays unknown.
Stage 0 rates, output caps and the explicitly assumed 100 ms guard cost are fixed.

## Break-even and checkpoint analysis

Freeze `T_E(s)=T_E0+K*s*C_swap`, K=2 mandatory LLM steps, and
`s*=(T_F-T_E0)/(K*C_swap)`. The code removes incremental within-request loading/
switch terms from logged E predictions while retaining initial cold load and
non-switch/escalation costs. C_swap is the equal-direction Stage 0 switch-minus-
warm plus unload increment, plus the declared assumed guard increment. Do not fit
coefficients to held-out outcomes. Thresholds outside the observed domain remain
outside; do not clip them to manufacture a crossing. Missing full plans produce
no threshold, with their counts reported.

Compare observed E-F time by fixed swaps-per-mandatory-step buckets: zero,
(0,.25), [.25,.5), [.5,.75), [.75,1), >=1, and by keep_alive 5m versus 0.
Natural buckets are observational and can differ in route composition and quality.
Only assess a savings reversal at comparable correctness; sparse/empty buckets or
absent crossings yield inconclusive/contradicted H2, not new bins. E's later
predictions use completed upstream outputs, so these are causal per-step model
predictions, not an oracle upfront F plan. A model mismatch is a finding.

Checkpoint effectiveness uses preserved controlled development evidence only:
resume success, duplicate committed-step counts, avoided calls/tokens, active wall
versus matched restart/baseline and checkpoint overhead. Keep workflow, regime,
fault type and repetition denominators separate. A 0-duplicate target excludes
uncommitted in-flight calls; no exactly-once claim. No new held-out recovery
experiment or retrospective confirmatory hypothesis is invented.

## Power and achievable confidence

Do not promise 3-point non-inferiority with 72 tasks/24 families. Even observing
zero E-only losses, an independent-binomial one-sided 95% loss upper bound is
`1-.05^(1/72)` = approximately 4.08%; treating 24 families as independent failure
units gives approximately 11.73%. At least **99 independent zero-loss trials** are
needed to put that bound below 3%. These are illustrative conservative bounds,
not the paired effect estimator, and cannot be rescued by calling 216 repeats
independent tasks.

`power_scenarios.json` contains explicit hypothetical discordance rates and
within-family correlations, not estimated success probabilities. With true mean
quality difference zero and discordance .10, normal-approximation NI power is
about .20 at independent N=72 and .12 at effective N=24. Discreteness, unequal
risks and cluster uncertainty make such approximations optimistic. Report the
achieved intervals and plausible effect range; an underpowered/inconclusive
answer is scientifically valid. No sample-size increase or rerun is triggered
by disappointing results without a separately reviewed new study.


## Stage 6D.2 panel matching amendment

Only original base E/F enter the primary analysis. Secondary comparisons use
contemporaneous references within the same named panel/task/regime/repetition.
No E/F reference is pooled with a different panel or primary base. Retention
comparisons use all four arms in one panel, not base versus later controls.
Family bootstrap retains all matched arms/repeats and reference dependence.
Joint ablations share their E reference; they do not create independent tasks.
New references are 1728 cells, solely for comparable control execution. Full
registered count is 6480; base remains 2592 and its byte-identical order is fixed.
No endpoint, margin, significance rule, scoring criterion or hypothesis changed.
Three-arm odd family strata use the mathematically minimal 0/2 or 2/4 predecessor
counts while columns remain exactly balanced; see SCHEDULING_AMENDMENT.md.
Panel-level additive offsets cancel in paired differences; no guarantee against
arbitrary nonlinear drift is asserted. Resource safety/identity gates remain active.
