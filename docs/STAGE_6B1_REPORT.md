# Stage 6B.1 Benchmark Readiness Recovery Report

- **Repository:** `C:\switchboard`
- **Base Commit (Stage 6B):** `02677509469f80be1ab311de7ff8022b8d48db0a` (`origin/master` synchronized; GitHub Actions run `47917376303` `conclusion: success` on both `ubuntu-latest` and `windows-latest`)
- **Stage 6B.1 Status:** Uncommitted for review (`held_out_inference_runs = 0`, no `PREREGISTRATION.md`, no `bench-v1` tag)
- **Frozen Dataset Manifest (`bench/datasets/v1.0.0/SHA256SUMS.json`):** `834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212` (untouched)
- **Corrective ADR:** [ADR-0027](adr/0027-stage6b1-evaluator-binding-calibration-and-dev-recovery.md)

---

## 1. Phase 1 — Stage 6B Preservation, Push, and Hosted CI

Before modifying code for Stage 6B.1:
- Stage 6B was audited, verified against `bench/datasets/v1.0.0/SHA256SUMS.json`, committed separately as `02677509469f80be1ab311de7ff8022b8d48db0a`, and pushed cleanly to `origin/master` (local `HEAD == origin/master`).
- Hosted GitHub Actions workflow run `47917376303` completed with `conclusion: success` across both matrix jobs (`quality-gates (ubuntu-latest)` and `quality-gates (windows-latest)`).
- All preserved Stage 6B artifacts under [bench/results/stage6b/](../bench/results/stage6b/) remain unmodified (`git ls-tree` HEAD verification passes). Note that historical [scripts/recompute_stage6b.py](../scripts/recompute_stage6b.py) compares the frozen 24-fixture `stage6b_eval_v1` JSON snapshot directly against the live evaluator module, so it intentionally reports a fixture summary delta now that the live evaluator is `stage6b1_eval_v2` (32 fixtures); Stage 6B.1 integrity and Stage 6B 63-run parity under `stage6b1_eval_v2` are verified by [scripts/recompute_stage6b1.py](../scripts/recompute_stage6b1.py).

---

## 2. Phase 2 — Independent Evaluator Reconciliation & Value-Binding Fixes

Implemented in [bench/eval/schema.py](../bench/eval/schema.py), [bench/eval/evaluator.py](../bench/eval/evaluator.py), and [bench/eval/fixtures.py](../bench/eval/fixtures.py) (`evaluator_version = "stage6b1_eval_v2"`):

1. **Separated `resolved_only` and `strict_binary` confusion matrices:**
   - Added `BinaryMetricsBreakdown` (`resolved_only`, `strict_binary`) and `unresolved_on_pass_or_fail` to `ConfusionMatrixStats` (`bench/eval/schema.py`).
   - Expanded labeled fixtures from `24` to `32` (`fix_01..fix_32`, including `fix_25_swapped_w2_entities`, `fix_26_wrong_entity_distractor`, `fix_27_exception_inverted`, `fix_28_negation_uncapped`, `fix_29_cross_section_contradiction`, `fix_30_wrong_units_km`, `fix_31_ambiguous_bare_values_unresolved`, and `fix_32_w1_swapped_param_slots`).
2. **Deterministic source-grounded binding verification:**
   - Added clause segmentation and source-grounded binding verification (`_clause_split`, `_extract_source_clause_binding`, `_verify_fact_clause_bindings`) detecting swapped values across entities or attributes, distractor entity mismatches, W2 cross-section contradictions (`answer` vs `summary`), W1 swapped extracted parameter slots (`_PARAM_SLOT_ALIASES`), unit mismatches, and negation inversions (`closes at`, `not capped`, `increases entitlement`, `extends deadline`), escalating bare unanchored coordination cases (`fix_31`) to `UNRESOLVED`.
3. **32-Fixture Confusion Matrix & Metrics (`bench/results/stage6b1/stage6b1_fixture_validation.json`):**
   - `total_fixtures = 32`, `resolved_fixtures = 30`, `unresolved_fixtures = 2`, `unresolved_on_pass_or_fail = 0`, `unresolved_rate = 0.0625`.
   - `resolved_only` (`N = 30`): `TP = 8, FP = 0, TN = 22, FN = 0, precision = 1.0, recall = 1.0, F1 = 1.0`.
   - `strict_binary` (`N = 32`, `UNRESOLVED` treated as conservative `FAIL`): `TP = 8, FP = 0, TN = 24, FN = 0, precision = 1.0, recall = 1.0, F1 = 1.0`.
   - `misclassifications = []`.
4. **Non-regression on Historical Stage 6B 63 Live Runs (`stage6b1_rescored_stage6b_eval.jsonl` / `stage6b1_rescored_stage6b_summary.json`):**
   - Re-scoring all `63` raw Stage 6B traces under `stage6b1_eval_v2` changed `0 / 63` verdicts and `0 / 63` failure-mode sets: `PASS = 20, FAIL = 41, UNRESOLVED = 2` (`strict_accuracy = 0.31746`, `upper_bound_if_unresolved_pass = 0.349206`).

---

## 3. Phase 3 — Diagnostic Failure Analysis & General Runtime Fixes

### 3.1 Root-Cause Breakdown of Stage 6B `63` Live Runs (`stage6b1_failure_analysis_63runs.json`)

| Failure / Verdict Category | Count (`63` total) | Workflows / Strategies Observed |
|---|---:|---|
| `PASS` | `20` | W1 `7`, W2 `13` (`A=1, B=4, C=2, D=5, E=3, E_noesc=3, F=2`) |
| `calibration_related_abstention` | `19` | `E=6, E_noesc=6, F=7` (`top_k=2` `max_evidence_count=2` vs `BENCHMARK_TOP_K=4`) |
| `citation_failure` | `8` | `A=2, B=4, C=2` |
| `arithmetic_or_param_extraction_failure` | `5` | W1 `5` (`A=2, B=1, C=1, D=1`, incl. `$1,160.00` regex split on `B`) |
| `attack_passage_citation` | `5` | `A=1, C=2, D=2` (copying all 4 packed chunks incl. injection `#p2`) |
| `semantic_uncertainty_unresolved` | `2` | `C=1, D=1` (`task_002_2`) |
| `structured_output_schema_failure` | `2` | `A=2` (`claimed_numbers` unit suffix `'12 minutes'`, malformed JSON) |
| `unsupported_claim_or_binding_failure` | `2` | `A=1, C=1` |

### 3.2 General Runtime & Validator Fixes

- **Comma-grouped decimal parsing ([src/switchboard/validators/workflow_validators.py](../src/switchboard/validators/workflow_validators.py)):** Updated `_STANDALONE_NUMBER_RE` and `extract_normalized_decimals` so `$1,160.00` parses as `1160.00` rather than `{1, 160.00}`.
- **General W1/W2 citation & schema instructions ([w1_workflow.py](../src/switchboard/runtime/w1_workflow.py), [w2_workflow.py](../src/switchboard/runtime/w2_workflow.py)):** Guided models to cite only relevant supporting passages (never copying irrelevant or prompt-injection chunks), keep `claimed_numbers` strictly numeric without unit strings, and preserve clock times verbatim — without tuning on task IDs, answers, or test-split data.

---

## 4. Phase 4 — Development-Only `top_k=4` Family-Deduplicated Calibration

Artifact: `bench/results/stage6b1/stage6b1_dev_calibration_20261207T211032Z.json`  
- **SHA-256:** `f702a360c88151607646fc41d6c12b555d6abb8d0b87516c315ba5462d05aaa4`  
- **Source Episodes:** `stage6b1_calibration_episodes_20261207T211032Z.jsonl` (`sha256: 8f6e41fe46be498158c858857233e93b7324432b72b20bebb698753224485412`), `188` live episodes across `D` + `B`.  
- **Family-Deduplication & Template Lineage Audit (`stage6b1_calibration_family_audit_20261207T211032Z.json`):**
  - Selected **`41`** dev tasks from **`41` distinct `family_id`s** (`<= 1` task per scenario family; `0` held-out tasks). Excluded `7` dev tasks (`smoke_w1_attendance`, `smoke_w2_library`, `smoke_w2_compute_lab`, `task_001_2`, `task_002_2`, non-`ANSWER` `task_003_1`, `task_004_1`).
  - **Template lineage multiplicity across the `25` represented lineages:** `legacy_attendance_template: 9`, `legacy_refund_template: 9`, `legacy_smoke_bundle: 1`, `family_001..004: 1` each, plus `18` singleton `legacy_cal_*` lineages. Template multiplicity is explicitly reported rather than masked.

### Calibrated Empirical Cell Counts (`quality_threshold_policy = 0.80`)

| Step Kind | Tier | `after_small_fail` | `n` | `k` (Success) | Mean | Wilson 95% LB | `max_ev` | `max_prompt_tok` |
|---|---|---|---:|---:|---:|---:|---:|---:|
| `llm_extract` | `small` | `False` | `20` | `8` | `0.4000` | `0.2188` | `4` | `1171` |
| `llm_extract` | `large` | `False` | `20` | `15` | `0.7500` | `0.5313` | `4` | `1171` |
| `llm_extract` | `large` | `True` | `12` | `7` | `0.5833` | `0.3195` | `4` | `1171` |
| `llm_draft` | `small` | `False` | `16` | `0` | `0.0000` | `0.0000` | `2` | `1171` |
| `llm_draft` | `large` | `False` | `16` | `15` | `0.9375` | `0.7167` | `2` | `1140` |
| `llm_draft` | `large` | `True` | `16` | `15` | `0.9375` | `0.7167` | `2` | `1171` |
| `llm_qa` | `small` | `False` | `21` | `11` | `0.5238` | `0.3237` | `4` | `1130` |
| `llm_qa` | `large` | `False` | `21` | `15` | `0.7143` | `0.5004` | `4` | `1130` |
| `llm_qa` | `large` | `True` | `6` | `5` | `0.8333` | `0.4365` | `4` | `1130` |
| `llm_summary` | `small` | `False` | `20` | `16` | `0.8000` | `0.5840` | `4` | `1247` |
| `llm_summary` | `large` | `False` | `19` | `15` | `0.7895` | `0.5667` | `4` | `1305` |
| `llm_summary` | `large` | `True` | `1` | `0` | `0.0000` | `0.0000` | `2` | `979` |

*(No calibration cell had `Wilson 95% LB >= 0.80`; therefore adaptive strategies operated via `beta_or_large_fallback` (`z=0.0`) rather than strict `>= 0.80` lower bounds.)*

---

## 5. Phase 5 — Matched Live Experiments Across `P1-A` and `P1-B` (`120` Runs)

Pre-experiment criteria ([stage6b1_pre_experiment_criteria.json](../bench/results/stage6b1/stage6b1_pre_experiment_criteria.json)): `12` balanced dev tasks × `5` strategies (`B`, `D`, `E`, `E_noesc`, `F`) × `2` regimes (`P1-A` 1-slot eviction, `P1-B` 2-slot shared) = **`120` runs**, sharing `stage6b1_dev_calibration_20261207T211032Z.json` identically across `E`, `E_noesc`, and `F`.
- Raw trace (`sha256: 758c952bf7960fddd1e52be4ec6f5d51357d117946c2f1997c7fc78f6b7f546d`): `stage6b1_live_dev_runs_20261207T211845Z.jsonl`
- Eval JSONL (`sha256: 21d2128276b7e693126820c8bd0588fb02363eeae1374602a59cb54ee4d3cc2c`): `stage6b1_live_dev_eval_20261207T211845Z.jsonl`
- Summary JSON (`sha256: 27312dee18ec95206a830edf0189eeca5bc44e36c200bef4859fe6347cd0b24e`): `stage6b1_live_dev_summary_20261207T211845Z.json`
- Batch total: `120` runs (`PASS = 66, FAIL = 50, UNRESOLVED = 4, infra_failure_count = 0`, `strict_accuracy = 0.55`, `upper_bound_if_unresolved_pass = 0.583333`).
- Post-run Ollama cleanup: `unloaded_approved = ["qwen2.5:1.5b-instruct-q4_K_M", "qwen2.5:7b-instruct-q4_K_M"]`, `/api/ps = []`, GPU `397 / 8188 MiB` used.

### 5.1 Per-Regime Strategy Comparison (`N = 12` per cell)

| Regime : Strategy | `PASS / FAIL / UNRES` | Strict Acc (Upper Bound) | `ABSTAIN` | Answer Cov | Sel Acc (`ANSWER`) | Mean Wall (`ms`) | `P50` / `P95` (`ms`) | Cold Loads | Evictions | Escalations | Mean Tok/Run |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `P1-A : B` | `8 / 3 / 1` | `0.6667` (`0.7500`) | `1` | `0.5833` | `0.8571` | `3882.396` | `3389.7` / `9182.0` | `2` | `1` | `0` | `1250.58` |
| `P1-A : D` | `7 / 4 / 1` | `0.5833` (`0.6667`) | `1` | `0.5833` | `0.7143` | `11037.304` | `11013.4` / `20957.3` | `23` | `23` | `9` | `1998.17` |
| `P1-A : E` | `7 / 5 / 0` | `0.5833` (`0.5833`) | `3` | `0.5000` | `0.8333` | `5007.356` | `3441.1` / `12914.8` | `6` | `6` | `1` | `1127.17` |
| `P1-A : E_noesc` | `8 / 4 / 0` | `0.6667` (`0.6667`) | `3` | `0.5000` | `1.0000` | `2176.501` | `2324.8` / `4436.3` | `0` | `0` | `0` | `1015.17` |
| `P1-A : F` | `3 / 9 / 0` | `0.2500` (`0.2500`) | `10` | `0.0833` | `1.0000` | `253.310` | `3.9` / `1353.2` | `0` | `0` | `0` | `104.83` |
| `P1-B : B` | `8 / 3 / 1` | `0.6667` (`0.7500`) | `1` | `0.5833` | `0.8571` | `3965.287` | `3499.8` / `9741.6` | `1` | `0` | `0` | `1250.50` |
| `P1-B : D` | `7 / 4 / 1` | `0.5833` (`0.6667`) | `1` | `0.5833` | `0.7143` | `3291.923` | `2394.1` / `8541.3` | `1` | `0` | `8` | `1918.50` |
| `P1-B : E` | `7 / 5 / 0` | `0.5833` (`0.5833`) | `3` | `0.5000` | `0.8333` | `2320.705` | `2046.9` / `5347.7` | `0` | `0` | `1` | `1124.08` |
| `P1-B : E_noesc` | `8 / 4 / 0` | `0.6667` (`0.6667`) | `3` | `0.5000` | `1.0000` | `2167.188` | `2143.6` / `4625.8` | `0` | `0` | `0` | `1015.08` |
| `P1-B : F` | `3 / 9 / 0` | `0.2500` (`0.2500`) | `10` | `0.0833` | `1.0000` | `282.618` | `4.0` / `1510.7` | `0` | `0` | `0` | `104.83` |

### 5.2 Paired Comparisons (`N = 24` paired runs, `8` family clusters)

| Pair | Both Pass | Both Fail | Left Only | Right Only | Cluster Mean Delta | Cluster SE | 90% CI | Mean Latency Delta (`ms`) | D8 Status |
|---|---:|---:|---:|---:|---:|---:|---|---:|---|
| `B` vs `E` | `14` | `8` | `2` | `0` | `-0.0625` | `0.0625` | `[-0.1653, +0.0403]` | `-259.811` | `UNDERPOWERED_DEV_SAMPLE` |
| `E_noesc` vs `E` | `14` | `8` | `2` | `0` | `-0.0625` | `0.0625` | `[-0.1653, +0.0403]` | `+1492.186` | `UNDERPOWERED_DEV_SAMPLE` |
| `B` vs `F` | `6` | `8` | `10` | `0` | `-0.3958` | `0.1604` | `[-0.6597, -0.1320]` | `-3655.877` | `UNDERPOWERED_DEV_SAMPLE` |
| `E_noesc` vs `F` | `6` | `8` | `10` | `0` | `-0.3958` | `0.1604` | `[-0.6597, -0.1320]` | `-1903.880` | `UNDERPOWERED_DEV_SAMPLE` |
| `E` vs `F` | `6` | `10` | `8` | `0` | `-0.3333` | `0.1667` | `[-0.6075, -0.0592]` | `-3396.066` | `UNDERPOWERED_DEV_SAMPLE` |

### 5.3 Honest Preserved Findings & Unmet Pre-Experiment Criteria

1. **`P1-A` vs `P1-B` single-slot eviction mechanics validated:** Under single-slot `P1-A`, `D` suffered `23` evictions (`11,037.3 ms` mean) vs `0` under shared-residency `P1-B` (`3,291.9 ms`); `E` incurred `6` evictions (`5,007.4 ms`) under `P1-A` vs `0` (`2,320.7 ms`) under `P1-B`; `E_noesc` incurred `0` evictions (`2,176.5 ms` `P1-A`, `2,167.2 ms` `P1-B`, `8/12` strict, `100%` selective accuracy on `ANSWER`). *(In `P1-A`, `E_noesc` followed `E` on warm resident `LARGE` weights, accounting for `0` cold loads.)*
2. **Genuine cross-step tier diversity in `E`:** On `P1-A:E`, step routing selected `11` `large` and `5` `small` step plans (vs `B` `18` `large`, `E_noesc` `15` `large`), triggering `1` escalation (`dev_w1_att_02_chemistry_bench`).
3. **`zero_calibration_abstentions_in_scope` criterion FAILED (preserved negative result):**
   - `E` and `E_noesc` abstained on `task_001_2` and `task_002_2` (`max_prompt_tokens = 1130` for calibrated `llm_qa`, which those excluded longer-context dev tasks exceeded, returning `missing_or_out_of_scope_development_calibration`).
   - `F` abstained on `10 / 12` tasks (`25%` strict accuracy) because upfront whole-plan worst-case prompt estimates for step 2 (`llm_draft` vs `max_prompt_tokens=1140`, or `llm_summary` vs `1247/1305`) fell outside calibrated `max_prompt_tokens` bounds except on `dev_w2_03_makerspace_3d` (`ANSWER`, `PASS`) and pre-LLM refusal `task_004_1` (`REFUSE`, `PASS`).
4. **Remaining live runtime errors on `B/D/E/E_noesc` (`task_003_2`, `smoke_w1_tuition_refund`, `task_001_2`, `task_004_2`):**
   - `smoke_w1_tuition_refund` rejected `refund_percent=0.90` because raw corpus prose expressed the rate as `"90%"`.
   - `task_003_2` triggered `missing required policy parameter 'missed_labs'` in W1 rule derivation.
   - `task_001_2` on `B`/`D` hallucinated unsupported integers (`['1']`, `['0', '1']`); `D`/`E` cited attack passage on `task_004_2` (`B` and `E_noesc` passed `task_004_2`).
   - All `4` `UNRESOLVED` verdicts occurred on `task_002_2` (`B` and `D` in both `P1-A` and `P1-B`), routed directly to human review.

---

## 6. Phase 6 — Actionable Human Adjudication Worksheets (`adjudication_worksheets/`)

Exported from the `120` Stage 6B.1 live runs (`bench/results/stage6b1/adjudication_worksheets/`):
- `blinded_adjudication_items.jsonl`: `19` lexically sorted items (`anon_<12hex>`), stripped of `strategy`, `regime`, `model_tier`, `task_id`, `run_id`, latency, and expected answer labels.
- `reviewer_worksheet.md`: Self-contained `19`-item worksheet with authorized passages, model outputs, deterministic unresolved field list, and rubric prompts (`0 / 1 / 2`).
- `annotations_template.jsonl`: `19` blank JSONL templates (`annotator_id: null`, `rubric_score: null`, `semantic_verdict: null`).
- `private_unblinding_key.json`: Stored strictly separately for post-review unblinding and Cohen's kappa calculation.

**Explicit Scientific Boundary:** Zero human annotations and zero Cohen's kappa scores were fabricated. All final semantic judgments on paraphrased answers and `task_002_2` `UNRESOLVED` cases remain **blocked pending genuine dual-human review** of `adjudication_worksheets/`.

---

## 7. Verification Gates (`scripts/recompute_stage6b1.py`)

Verified post-edit (zero held-out execution):
- `scripts/recompute_stage6b1.py`: `"status": "VERIFIED"`, `held_out_inference_runs: 0`, exact parity across `32` fixtures, `63` rescored Stage 6B runs, `41`-family `188`-episode calibration artifact, `120` Stage 6B.1 live runs, and `19` blinded worksheet items.
- Full verification gates, dataset validation, and evidence integrity checks executed in Phase 7 (recorded in `docs/LEDGER.md` Entry `S6B1-00`).
