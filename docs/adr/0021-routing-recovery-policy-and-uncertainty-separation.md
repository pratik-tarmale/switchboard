# ADR-0021: Routing Recovery Policies and Separation of Statistical Uncertainty from Execution Safety

**Status:** Proposed / Implementation Design (Stage 4E — written prior to live recovery evaluation)
**Date:** 2026-12-07 (IST)
**Base:** `163b33d` (Stage 4D)

## Context

Stage 4D (`163b33d`) calibrated Strategies `E`, `E_noesc`, and `F` from `36` independent development tasks (`18` `W1`, `18` `W2`, artifact `bench/results/stage4d_dev_calibration_20261207T090924Z.json`) and executed `24` matched live development runs across `E`, `E_noesc`, and `F` under `P1-A` and `P1-B` (`bench/results/stage4d_ef_summary_20261207T091716Z.json`). All offline quality gates passed (`214 passed, 3 skipped`), **but adaptive routing effectiveness was blocked (`24/24 ABSTAIN`, `0/24 ANSWER`)**.

### Root-Cause Mathematical Diagnosis

1. **Small-`N` Wilson 95% Lower-Bound Cliff under D6 (`48`-task dev split):**
   Because the v3 specification (`Section 7`, `D5`, `D6`) allocates `~48` tasks (`40%` of `120`) to development—yielding `n = 18` tasks per workflow (`<= 24` even if the entire dev split were spent on calibration)—even near-perfect empirical accuracy fails a 95% Wilson lower bound (`z = 1.96`) against `quality_threshold = 0.80`:
   - `llm_qa, complex, large`: `17/18 = 0.9444`, Wilson 95% LB = `0.7424 < 0.80` -> rejected.
   - `llm_summary, complex, small`: `15/17 = 0.8824`, Wilson 95% LB = `0.6566 < 0.80` -> rejected.
   - `llm_summary, complex, large`: `14/17 = 0.8235`, Wilson 95% LB = `0.5897 < 0.80` -> rejected.
   - `llm_draft, complex, large`: `14/18 = 0.7778`, Wilson 95% LB = `0.5479 < 0.80` -> rejected.
   - Only `llm_extract, complex, large` (`18/18 = 1.0000`, LB = `0.8241 >= 0.80`) passed.
2. **Request-Level Union-Bound Impossibility under D6:**
   Strategy `F` aggregates `K = 2` mandatory LLM steps via the assumption-free union bound `L_req = max(0.0, 1 - sum(1 - L_i))`. Satisfying `L_req >= 0.80` requires each step lower bound `L_i >= 0.90` on average. Even at `100%` observed empirical success (`k = n`), a Wilson 95% lower bound `n / (n + z^2) >= 0.90` requires **`n >= 35` tasks per workflow** (`>= 70` calibration tasks across `W1` and `W2`), which is mathematically impossible inside a `48`-task dev split without violating `D6`.
3. **Conflation of Statistical Sample Uncertainty with Execution Safety:**
   In Stage 4A–4D (`AdaptiveStepRouter` / `AdaptiveRequestRouter` + `AdaptiveCostModel`), failing the statistical quality criterion (`selected_tier is None`) immediately terminated grounded tasks as `ABSTAIN` **before** attempting `ModelTier.LARGE`, even though Strategy `B` (`4/4 ANSWER` in Stage 3C) executes the safety floor and Switchboard's deterministic runtime controls (`PolicyGate`, `DeterministicBM25Retriever`, `ContextPacker`, `ResourceGuard`, `SwitchboardStepValidator`, and cumulative execution budgets) already enforce safety, policy compliance, citation grounding, numerical consistency, and hardware bounds on every model attempt.

### Dev-Split Integrity Audit (`D6`)

- Stage 4D calibration dataset (`bench/dev_calibration/dataset.py`): `36` independent synthetic tasks (`18` `W1` + `18` `W2`), unique per `task_id`. `DevCalibrationArtifact` rejects any duplicate `(task_id, step_id, tier, after_small_failure)` entries, preventing repeated-task inflation.
- Stage 3C/4D/4E matched evaluation suite (`build_dev_corpus()` / `switchboard_dev_v1`): `4` independent grounded tasks (`2` `W1` + `2` `W2`).
- Total development tasks used: `36 + 4 = 40 <= 48` (`83.3%` of `D6`'s `48`-task development budget), `0` shared tasks between calibration and live smoke evaluation, and `0` held-out tasks accessed (`bench-v1` remains uncreated/untouched).

## Decision

We retain the original Stage 4A–4D behavior verbatim as `RecoveryPolicyMode.STRICT_WILSON_ABSTAIN` (default on `CostPolicy`) and introduce an explicit `RecoveryPolicyMode` dimension on `CostPolicy` (shared identically across `AdaptiveCostModel.select` for Strategy `E`/`E_noesc` and `AdaptiveCostModel.select_request` for Strategy `F`):

### Candidate Policies Investigated

1. **`strict_wilson_abstain` (Comparator — Stage 4A–4D Original):**
   - Step score: empirical Wilson 95% lower bound (`success.lower`); Request score: `max(0.0, 1 - sum(1 - step_score))`.
   - Qualification: `score >= quality_threshold (0.80)` and `budget_eligible`.
   - On empty eligible set: halt (`ABSTAIN` if statistical evidence insufficient; `FAILED` if budget exhausted or timing missing).
   - **Pre-experimental analytical expectation:** `0/24 ANSWER` (`24/24 ABSTAIN`) as already established in Stage 4D.

2. **`beta_penalized_abstain` (Smoothed Posterior Mean + Uncertainty Penalty, No Fallback):**
   - Uniform Beta(1, 1) Laplace smoothing (`m = (k + 1) / (n + 2)` for `n >= 1`, standard error `sd = sqrt(m * (1 - m) / (n + 3))`) with configurable penalty `beta_penalty_z` (`default = 1.0`, ~84% one-sided uncertainty margin; `0.0` yields pure Bayes expected success). Uncalibrated cells (`n = 0`) yield `score = 0.0` (never fabricated from prior alone).
   - Conditional escalation (`E`) uses bounded composite `(init_score + fail_score * cond_score)` clamped to `[0, 1]` with `0` extra credit when conditional calibration `n_cond == 0`. Request score (`F`) preserves the assumption-free union bound `max(0.0, 1 - sum(1 - step_score))`.
   - No `LARGE` fallback when no tier meets `quality_threshold (0.80)` -> halts as `ABSTAIN`.
   - **Pre-experimental analytical expectation on `stage4d_dev_calibration_20261207T090924Z.json`:** Even at `beta_penalty_z = 0.0` (zero penalty), `(llm_draft, large)` (`15/20 = 0.750 < 0.80`) and all `F` union bounds (`<= 0.700 < 0.80`) still abstain; at `beta_penalty_z = 1.0`, `llm_draft` (`0.655`), `llm_summary`, and `F` all abstain. Tests empirically whether smoothing alone suffices without fallback.

3. **`strict_or_large_fallback` (Strict Wilson Gate for Adaptive Choice + Budget-Guarded `LARGE` Fallback):**
   - Keeps the exact Stage 4A–4D Wilson 95% lower-bound `>= 0.80` rule as the sole statistical certification threshold for selecting a tier (never relaxes `0.80`, never lowers statistical proof needed to earn `SMALL` speedup).
   - **Uncertainty-vs-safety separation:** If NO tier passes the strict quality threshold, rather than pre-emptively `ABSTAIN`ing when `LARGE` is safe to execute, if and only if:
     1. All evaluated steps have development calibration for `LARGE` (`require_calibration_for_fallback=True` -> `task_count >= 1`; out-of-scope / uncalibrated workloads still `ABSTAIN`), AND
     2. `LARGE` has valid timing calibration and passes cumulative attempt/latency budgets (`budget_eligible == True`),
     the shared cost model selects `ModelTier.LARGE` with `used_fallback=True` (`rule_id=strategy_{e|f}_recovery_fallback_large`), leaving actual output admissibility to `PolicyGate`, `ResourceGuard`, and `SwitchboardStepValidator`.
   - **Specification justification:** Spec `Section 1` and `Section 5` designate `LARGE` (Strategy `B`) as the quality anchor against which `E` and `F` are evaluated (`D8` `-3 pts` non-inferiority). When finite `48`-task dev calibration cannot statistically certify `>= 0.80` at 95% confidence for a step (or `F`'s union bound), falling back to budget-eligible `LARGE` preserves Strategy `B`'s safety/quality floor without relaxing `SMALL` eligibility or weakening validators.
   - **Expected limitation (recorded upfront):** At `n = 18`, strict Wilson rejects `SMALL` on every step, so `E`, `E_noesc`, and `F` should all execute `LARGE` everywhere (coverage recovery via conservative collapse onto `B`).

4. **`beta_or_large_fallback` (Smoothed Posterior Score for Adaptive Selection + Budget-Guarded `LARGE` Fallback):**
   - Evaluates tiers against `quality_threshold = 0.80` using the Stage 4E Beta(1, 1) smoothed rule (`score = max(0.0, m - beta_penalty_z * sd)` for calibrated cells `n >= 1`, `0.0` for uncalibrated `n = 0`), falling back conservatively to calibrated, budget-eligible `LARGE` (`used_fallback=True`) whenever no tier meets `0.80`.
   - Evaluated cleanly at two pre-specified settings without post-hoc threshold tuning:
     - `beta_penalty_z = 1.0` (`~84%` one-sided penalized Beta): expected to stay near `LARGE` across W1/W2 given `n=18`.
     - `beta_penalty_z = 0.0` (Bayes Beta(1, 1) posterior expectation — aligns Spec `Section 5`'s expected-success framing without fabricating `n = 0` evidence): on frozen `stage4d_dev_calibration_20261207T090924Z.json`, analytically predicts:
       - `E` (`llm_extract`: `SMALL+esc` `0.935 >= 0.80`; `llm_draft`: `LARGE` fallback; `llm_qa`: `LARGE` chosen over slower `SMALL+esc`; `llm_summary`: `SMALL` `16/19 = 0.842 >= 0.80`),
       - `E_noesc` (`LARGE` on `llm_extract`, `llm_draft`, `llm_qa`; `SMALL` on `llm_summary`),
       - `F` (`LARGE` fallback on both W1 and W2 due to request-level union bound).

### Preserved Safety & Integrity Invariants

Under ALL recovery modes:
- `SwitchboardStepValidator` (citations bounded to supplied prompt context, exact Decimal calculator equality on W1, numerical & entailment checks on W2), `PolicyGate` (`REFUSE`), empty-retrieval `ABSTAIN`, `ResourceGuard` VRAM/RAM gates, and cumulative latency/attempt/escalation budgets remain **100% unmodified and enforced**.
- No task-ID, expected-answer, or keyword heuristics exist in routing.
- `E`, `E_noesc`, and `F` invoke the exact same `CostPolicy`, timing calibration (`stage0_p1_timings()`), and dev quality artifact (`stage4d_dev_calibration_20261207T090924Z.json`).

## Pre-Declared Experimental Comparison Plan & Selection Criteria

Before collecting live Stage 4E results, we lock the experimental protocol on the `4` matched `switchboard_dev_v1` tasks (`2` `W1`, `2` `W2`) across both `P1-A` (`SINGLE_MODEL`) and `P1-B` (`SIMULTANEOUS`):
- **Strategies evaluated:** `B` (fixed-large baseline), `E` (adaptive step-level with escalation), `E_noesc` (adaptive step-level, `max_escalations=0`), and `F` (adaptive request-level).
- **Policies evaluated:**
  - Strict comparator (`strict_wilson_abstain` — cross-checked offline & from Stage 4D artifact `stage4d_ef_summary_20261207T091716Z.json`).
  - Analytical check of `beta_penalized_abstain` (`z = 1.0` & `z = 0.0`) documenting workflow abstention counts.
  - Full live runs under BOTH `strict_or_large_fallback` AND `beta_or_large_fallback` (`beta_penalty_z=0.0`, plus penalty sensitivity `beta_penalty_z=1.0` offline/trace comparison), paired directly with fresh matched live `B` runs in the same environment (`8` runs per policy block across `2` regimes x `4` tasks -> `B`, `strict_or_large_fallback` `{E, E_noesc, F}`, and `beta_or_large_fallback` `{E, E_noesc, F}`).
- **Selection & reporting criteria:**
  1. **Admissibility:** Zero regression in grounded correctness vs `B`, zero validator/policy relaxations, zero resource aborts, post-run approved residency cleanup `[]`.
  2. **Coverage & Separation:** Recovery from Stage 4D's `0/24 ANSWER` abstention back to grounded answering while preserving abstention on uncalibrated (`quality=()`) / unanswerable inputs.
  3. **Diversity vs Collapse:** Report honestly whether each candidate policy recovers coverage via `LARGE`-only collapse (`strict_or_large_fallback`, `beta_penalty_z=1.0`) or produces justified step-level tier specialization (`beta_or_large_fallback`, `z=0.0`), along with measured latency, escalation rates, model switches, evictions, and any failed `SMALL` attempts triggered by recovery.

## Consequences & Deferred Scope

- No SQLite checkpointing/resume, no learned router (`H4`), and no held-out `bench-v1` evaluation are included in Stage 4E.
- Held-out evaluation (`bench-v1`) remains gated on Stage 5 acceptance of the selected recovery policy and calibration artifact.
