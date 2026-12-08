# ADR-0029: Final methodology and preregistration candidate

Status: Proposed for author review; Stage 6C uncommitted; bench-v1 not created.
Date: 2026-12-08 (Asia/Calcutta).

Stage 6B.2 is separately committed/pushed as
585d12693dfcf7ad28ceb9963c86831ed286aec7. Its negative development finding is
preserved: B 9/12, F 7/12, E 5/12 per regime; 70 PASS, 38 FAIL, 12 UNRESOLVED.
The new methodology must not tune routes to reverse those observations.

Freeze the same shared 188-episode calibration and Beta z=0/LARGE fallback policy,
with explicit prompt-only out-of-support handling and unchanged execution guards.
Copy calibration bytes into the new `-text` freeze directory for reproducibility;
do not recollect calibration. F's causal future features and whole-plan union
bound necessarily differ from E's later observed local step features. Unknown
quality remains unknown. Structural support failures may remain valid outcomes.

Freeze six base strategies, two regimes and 72 tasks: 864 base cells. Honor the
specification's three timing repeats: 2592 base executions. Declare the separate
no-escalation, residency/budget and keep_alive=0 controls in advance, yielding
4752 total executions. Counterbalance all variants in the same task blocks.
No learned-router fitting or P2 profiling is added to this stage; H4/RQ5 remain
explicitly untested. Existing checkpoint fault evidence is secondary development
evidence, not retroactively confirmatory held-out evidence.

The frozen v4 evaluator composes preserved v3 with every named calculator operand,
including query counts and amounts. This closes a general right-total/wrong-input
gap without changing truth, routing or historical scorers. Synthetic regressions
and full historical raw rescoring check it independently. UNRESOLVED remains
strictly incorrect; genuine human review/sensitivity is separate and never invented.

Use 10,000 paired bootstrap draws, primary family clusters, fixed 3-point margin
and explicit missing/early-termination handling. Report both task and cluster
uncertainty. A degenerate bootstrap cannot justify zero uncertainty: use the
declared bounded-difference safeguard. Seventy-two tasks and twenty-four families
may be insufficient to establish 3-point non-inferiority; inconclusive/negative
answers are acceptable. No selective retries or endpoint substitution.

A separate label-blind controller adds durable per-attempt records, SQLite/WAL
progress, atomic final files, batch exclusion locks, hash checks and an annotated
tag gate. Started uncertain cells are explicitly sealed as infrastructure failures;
only unstarted cells continue. Completed records are adopted after a crash window,
never duplicated. Historical dev-only adapter and runtime policies remain intact.

Read-only preflight found Ollama 0.40.21 versus Stage 0's 0.40.19. Pin the current
server/GPU/Python identity and disclose rate/calibration transfer uncertainty;
do not run another exploratory tuning cycle. Human review, power, calibration
coverage, clean-clone verification and author acceptance remain visible limits.
No tag or held-out inference is authorized by candidate preparation.
