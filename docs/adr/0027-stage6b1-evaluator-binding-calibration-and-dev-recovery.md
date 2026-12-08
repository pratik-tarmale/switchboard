# ADR-0027: Stage 6B.1 Evaluator Value Binding, `top_k=4` Dev Calibration, and Matched Recovery Diagnostics

- **Status:** Accepted (Stage 6B.1 — Development Only; Uncommitted for Review)
- **Date:** 2026-12-08 (Asia/Calcutta)
- **Supersedes / Refines:** Extends [ADR-0026](0026-independent-evaluator-and-stage6b-benchmark-integration.md) without modifying frozen Stage 6B (`0267750`) or Stage 6A (`bench/datasets/v1.0.0`) artifacts.

## Context

Stage 6B was committed separately at `02677509469f80be1ab311de7ff8022b8d48db0a` and verified green on GitHub Actions CI run `47917376303` across both `ubuntu-latest` and `windows-latest`. However, Stage 6B left confirmatory benchmark readiness blocked on four documented issues:

1. **Evaluator confusion-matrix denominator reporting and swapped-value false positive:** The 24-fixture confusion matrix mixed `resolved` and `UNRESOLVED` counts in a single headline table, and `fix_24_boundary_swapped_numeric_attribution` remained a documented false positive (`precision = 0.8889`).
2. **Calibration scope mismatch:** `stage4d_dev_calibration` had been collected at `top_k=2` (`max_evidence_count=2`), causing `E`, `E_noesc`, and `F` to conservatively abstain across `top_k=4` Stage 6B runs (`19 / 63` calibration-related abstentions).
3. **Runtime validation and citation prompt defects:** Comma-grouped numbers (`$1,160.00`) split into `1` and `160.00` inside `extract_normalized_decimals`, while W2/W1 prompt instructions lacked selective supporting-citation guidance on injection-laden 4-passage packs and concise schema guidance.
4. **Actionable human adjudication worksheets:** The blinded exporter needed ready-to-fill human worksheets (`reviewer_worksheet.md` and blank `annotations_template.jsonl`) with zero fabricated human labels.

## Decision

1. **Upgrade independent evaluator to `stage6b1_eval_v2` with dual metrics and deterministic subject–relation–value–unit binding (`bench/eval/`):**
   - Report both `resolved_only` (`N = 30`) and `strict_binary` (`N = 32`, treating `UNRESOLVED` as conservative failure) alongside `unresolved_rate` (`2 / 32 = 0.0625`) on `ConfusionMatrixStats` (`BinaryMetricsBreakdown`).
   - Add source-grounded clause binding verification (`_clause_split`, `_extract_source_clause_binding`, `_verify_fact_clause_bindings`), cross-section contradiction checks (`W2` `answer` vs `summary`), W1 extracted parameter slot verification (`_PARAM_SLOT_ALIASES`), and expanded negation/exception triggers without altering ground truth or fabricating semantic labels.
   - Add eight independent adversarial regression fixtures (`fix_25..fix_32`, expanding the suite from `24` to `32` fixtures) while preserving `bench/results/stage6b/*` byte-for-byte untouched and writing Stage 6B.1 outputs under `bench/results/stage6b1/`.
2. **Fix general comma-grouped numeric parsing and selective citation instructions in runtime (`src/switchboard/`):**
   - Support comma-grouped decimals (`1,160.00`) in `_STANDALONE_NUMBER_RE` and `extract_normalized_decimals` (`src/switchboard/validators/workflow_validators.py`).
   - Refine `_w1_step_schema_instruction` and `_w2_step_schema_instruction` so prompts instruct citing only relevant supporting passages (not planted injection passages), keeping `claimed_numbers` strictly numeric, and preserving clock times verbatim, without tuning on task IDs, answers, or test-split fixtures.
3. **Re-calibrate at `BENCHMARK_TOP_K=4` using strictly deduplicated development families (`<= 1` task per `family_id`):**
   - Select `41` unique development `family_id`s (`7` withheld/excluded including correlated family duplicates, non-`ANSWER` tasks, and `smoke_w1_attendance`/`smoke_w2_library`/`smoke_w2_compute_lab`/`task_001_2`/`task_002_2`), collecting `188` real `D`+`B` episodes across `25` template lineages under `dev_topk4_family_dedup_v1` (`stage6b1_dev_calibration_20261207T211032Z.json`, zero fabricated observations, threshold `0.8` unchanged).
4. **Keep Strategy F request-level commitment strict and preserve negative calibration-boundary results:**
   - Do not weaken `max_prompt_tokens` out-of-scope checks or `q_lb` bounds for Strategy `F` or `E`. Record honestly where longer withheld prompts (`task_001_2`, `task_002_2`) or Strategy `F`'s upfront worst-case workflow token estimates exceed calibrated `max_prompt_tokens`, leaving Stage 6B.1 as diagnostic/recovery evidence prior to preregistration.
5. **Maintain Stage 7 discipline:**
   - Zero held-out inference (`held_out_inference_runs == 0`), no `PREREGISTRATION.md`, no `bench-v1` tag, no fabricated human annotations or Cohen's kappa.

## Consequences

- `stage6b1_eval_v2` reaches `32/32` exact fixture classifications (`TP=8, FP=0, TN=22 resolved / 24 strict, FN=0, F1=1.0` on both `resolved_only` and `strict_binary`, `unresolved_rate=0.0625`), and changes `0/63` verdicts when re-scoring Stage 6B (`PASS=20, FAIL=41, UNRESOLVED=2`).
- Preserved historical `scripts/recompute_stage6b.py` still checks the original Stage 6B `24`-fixture snapshot against the live evaluator code and therefore stops at the Stage 6B fixture count assertion; Stage 6B.1 parity is verified independently by `scripts/recompute_stage6b1.py` without modifying frozen Stage 6B files.
- `qwen2.5:1.5b` failed `16/16` calibrated `llm_draft` episodes under `BENCHMARK_TOP_K=4`, and withheld longer prompts (`task_001_2`, `task_002_2`) triggered genuine out-of-scope `max_prompt_tokens` boundaries under `E`/`E_noesc` (`3/12` abstentions) and Strategy `F` (`10/12` abstentions). Consequently, benchmark readiness remains incomplete until calibration covers full dev prompt lengths / workflow-plan step bounds and genuinely blinded human semantic adjudication completes on `adjudication_worksheets/`.
