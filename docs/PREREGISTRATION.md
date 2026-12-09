# Switchboard v3 experimental preregistration candidate

Date: 2026-12-08 (Asia/Calcutta). **Review candidate, not accepted or tagged.**
No held-out inference has occurred. The author must review and accept these
artifacts, commit them separately, and create the annotated `bench-v1` tag before
execution. This stage does not create that tag or authorize execution.

Authority: [v3 specification](../specs/Switchboard_v3_Build_Spec.pdf), Sections
1, 5, 7, 8, 13 and accepted decisions D1-D12; frozen data from Stage 6A.
Implementation base: Stage 6B.2 commit
`585d12693dfcf7ad28ceb9963c86831ed286aec7`. The source and document hashes in
`bench/configs/bench_v1/freeze_manifest.json` identify this candidate's exact methods.

## Hypotheses from the specification

The scientific hypotheses are retained, including their possibility of failure:

| ID | Original question / hypothesis | Role in this protocol |
|---|---|---|
| RQ1 / H1 | Step-level routing (E) reduces total inference time and p95 latency vs request-level routing (F) at matched task quality. | Confirmatory primary question. Primary endpoint is total end-to-end wall time, including load/swap, subject to quality non-inferiority. Full H1 additionally requires inference-time and p95 improvement. |
| RQ2 / H2 | Savings shrink and reverse above a break-even swap/escalation rate predicted by the cost model (Section 5). | Prespecified mechanistic secondary analysis; natural swap buckets are observational, not randomized causal effects. |
| RQ3 / H3 | Residency awareness is necessary: E without residency cost performs worse than E on latency with equal quality. | Prespecified residency ablation. |
| RQ4 / H4 | A learned router does not beat transparent rules on this data size (testing, not assuming). | Explicitly deferred: no learned artifact exists. No conclusion about H4 may be drawn from this matrix. The specification makes the learned variant an optional ablation, not a dependency. |
| RQ5 | Do conclusions hold across two hardware profiles? | Explicitly deferred. P1-A/P1-B are residency regimes on one machine, not two hardware profiles. A P2 study needs a separate reviewed extension. |

Primary comparison: E minus F on P1-A, 72 held-out tasks in 24 families, three
timing repeats. Lower wall time favors E. Quality margin is exactly **-0.03**
(three percentage points), E minus F. P1-B is a prespecified secondary replication;
it cannot replace P1-A after results are observed. Do not pool regimes.

The primary endpoint is supported only when the family-paired one-sided 95%
quality lower bound is strictly above -0.03, the paired two-sided 95% wall-time
difference interval is wholly below zero, and no latency is missing/imputed.
Full H1 additionally requires upper 95% bounds below zero for total inference
executor time and p95 wall-time differences. All conditions form an intersection
test; no favorable endpoint can substitute for a failed condition. Report failure
or inconclusiveness without changing the margin, hypotheses or thresholds.

## Frozen methodology

Use `experiment.json` verbatim. E/E_noesc/F use the same Stage 6B.1 top_k=4
41-family, 188-episode calibration, copied byte-for-byte to the frozen directory
(`f702a360c88151607646fc41d6c12b555d6abb8d0b87516c315ba5462d05aaa4`). There
are zero new calibration episodes. Primary policy is the Stage 6B.2
`beta_or_large_fallback`, Beta penalty z=0, quality threshold 0.80, with explicit
prompt-only structural LARGE fallback enabled. This is a frozen policy choice,
not a claimed calibrated success probability or a response to held-out outcomes.

Beyond observed prompt length, quality stays unknown (n=0, mean absent, [0,1]).
LARGE fallback requires matching step kind, complexity, evidence/schema/output
support and the validated context envelope. Unsupported evidence counts still
abstain. Do not expand support, invent probabilities, add task-specific routes or
recalibrate on held-out data. Original strict policies and negative development
results remain historical comparators; they are not silently rewritten.

F commits to one tier before future generated outputs, selected citations and
calculator results exist. Its step-specific future prompt features are causal
output-cap approximations, not guaranteed bounds. E sees completed upstream
outputs when making later decisions. Both use the same per-cell uncertainty
assumptions; F's whole-plan union bound and E's local threshold do not imply
identical workflow guarantees. These unavoidable information differences are
part of the declared comparison, not evidence leakage.

D/E may escalate SMALL to LARGE once per eligible LLM step, at most twice per
workflow, within unchanged hard runtime budgets. Only schema, citation, factual
support and arithmetic validator failures are eligible. Policy denial, missing
evidence and infrastructure failure do not escalate. A/B/C/F and E_noesc have
zero escalations. E_noesc versus F is a matched no-escalation comparison within
the same task/repeat/regime blocks. Runtime validators and ResourceGuard always
execute, including in ablations.

## Matrix and comparison panels (Stage 6D.2 pre-execution amendment)

The base is unchanged: 72 tasks x A-F x two regimes x three repeats = 2592.
Three contiguous comparison panels contain F/E_noesc (864), E with its residency
and budget ablations (1296), and E/F at both 5m and zero retention (1728).
Controls plus references total 3888; full registered total is 6480. The 1728 new
E/F references are required to avoid phase/time-confounded control comparisons.
They are not added to the primary estimand or counted as new independent tasks.
See SCHEDULING_AMENDMENT.md for proof, ordering, matching, minimum imbalance and
unchanged base hash. The earlier eleven-way schedule and rejected five-control
pool remain historical versions, not the active schedule. Only base execution
is authorized before review; controls remain a separately approved later phase.

No live checkpoint-fault supplement is added to the 4,752 runs. Existing frozen
Stage 5B/5C controlled development fault evidence is analyzed descriptively for
checkpoint effectiveness: validated outputs, duplicate committed steps, avoided
calls/tokens, and resume-minus-restart active wall time. Process-kill resume does
not claim exactly-once execution of an uncommitted in-flight step. Those exposed
development findings cannot serve as new confirmatory held-out evidence.

## Scoring, analysis and human review

Primary binary correctness is frozen `stage6c_eval_v4`: v3 plus named binding of
every passage/query calculation operand, including counts hidden by a capped
total. No frozen answer is changed. PASS=1; FAIL/UNRESOLVED/missing/infrastructure
failure=0. Three repeats are averaged within task before paired inference; they
do not increase the number of independent tasks/families. Runtime ANSWER is not
correctness. Human labels never come from compared models.

The [statistical plan](STATISTICAL_ANALYSIS_PLAN.md) fixes 10,000-resample paired
bootstrap inference, family dependence, a degenerate-bootstrap safeguard,
asymmetric unresolved sensitivity, missing data, coverage/risk and power limits.
Secondary A-D, E_noesc/F, H2/H3, budget and keep-alive comparisons get labeled
descriptive intervals, not extra unadjusted confirmatory claims. No hypothesis
may be selected from secondary results to replace a negative primary result.

Blinded review instructions, import/reconciliation, provenance and a fixed
stratified sample are in [BLINDED_REVIEW_INSTRUCTIONS](BLINDED_REVIEW_INSTRUCTIONS.md).
If real reviewers remain unavailable, strict deterministic scores stay primary,
UNRESOLVED remains zero, and semantic confidence is explicitly limited. Genuine
dual-human review is required for the companion semantic assessment; no agreement
or adjudicated score is invented. Human sensitivity never silently replaces the
preregistered primary metric.

## Original project acceptance criteria

These specification criteria are retained; this preregistration is not evidence
that all are met. A negative scientific answer does not itself fail A3.

| ID | Specification criterion | Evidence obligation / current limit |
|---|---|---|
| A1 | Real measurements on >=1 profile (>=2 for 'hardware-aware'). | P1 exists; P2 remains deferred. |
| A2 | Fair comparison A-F on identical frozen tasks. | Input/config hashes and matched 864-cell base matrix. |
| A3 | Headline E vs F answered with CIs and non-inferiority. | Report supported, contradicted or inconclusive; no superiority prerequisite. |
| A4 | Break-even predicted and tested. | Frozen formula, predictions, measured swap buckets and keep-alive control; report model mismatch. |
| A5 | Residency ablation done. | E/E_minus_residency matched CIs. |
| A6 | Leakage-controlled split and pre-registration. | Frozen split, reviewed preregistration commit and bench-v1 before inference; tag not yet created. |
| A7 | Reliability proven. | Three fault classes in CI/local historical evidence, duplicates target zero; no exactly-once claim for in-flight calls. |
| A8 | Safety proven. | Unauthorized executions target zero; injection results and false refusals reported. |
| A9 | Reproducible. | Pinned artifacts/digests, durable controller and independent recomputation; clean-clone verification still required. |
| A10 | Deployed. | HTTPS replay site/video remain future work outside Stage 6C. |
| A11 | Author mastery. | Author must defend Appendix B; no automated claim of mastery. |

Review conditions: resolve or explicitly accept calibration/semantic/power
limitations; verify local and hosted gate evidence; commit this candidate without
held-out inference; only then consider the final tag. The tag candidate records
contents and preconditions but never creates a tag automatically.


The Stage 6D.2 scheduling amendment is pre-execution, without any held-out results.
No hypothesis, margin, scoring rule or model/routing/generation value changed.
