# Switchboard Stage 6B Report: Independent Evaluation Framework & Dev-Only Benchmark Integration

**Date:** 2026-12-08  
**Baseline Commit (Stage 6A):** `5b4c0616e8c3c6d76690fd5971cc972a686842e4`  
**Stage 6B Working Tree Status:** Uncommitted for review (`held_out_inference_runs = 0`)  
**Authoritative Spec:** [`specs/Switchboard_v3_Build_Spec.pdf`](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (`SHA-256: 17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)

---

## 1. Stage 6A Verification, Commit, and Synchronization

Prior to any Stage 6B changes, the uncommitted Stage 6A candidate dataset (`bench/datasets/v1.0.0`) was audited independently:
- Manifest integrity verified verbatim: `bench/datasets/v1.0.0/SHA256SUMS.json` SHA-256 `834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212`.
- Static dataset validation (`scripts/validate_dataset.py`): `PASS` across all `120` tasks (`48` dev / `72` held-out; `51` arithmetic answers verified; `0` family, template, or task-ID cross-split overlaps).
- All five Stage 6A local gates passed (`ruff check --no-cache .`, `ruff format --check --no-cache .`, `mypy` on `39` `src` + `8` dataset/script files, `pytest`: `298 passed, 3 skipped`), alongside `scripts/verify_evidence.py` (`18` SHA entries, `99` HEAD blobs, `264` files scanned, `0` credential hits) and `git diff --check`.
- Committed separately as `5b4c0616e8c3c6d76690fd5971cc972a686842e4` (`39 files changed, 13781 insertions(+)`) and pushed to `origin/master`; remote HEAD matched local HEAD identically.

---

## 2. Independent Post-Hoc Evaluator & Blinding Architecture

- **Structural Separation (`bench/eval/` vs `src/switchboard/`):** Production runtime code never imports `bench.eval` or `bench.dataset` and never receives `expected_terminal`, `expected_facts`, `difficulty`, or `held_out` inputs. Automated tests verify zero leakage across `src/switchboard/`.
- **Eleven Correctness Dimensions (`bench/eval/evaluator.py`):** Evaluates completed run traces against frozen ground truth and task-scoped corpus passages (`task.document_ids` only) across outcome, independent `Decimal` AST arithmetic + operand provenance, required structured facts, citation scope/hash/attack-passage checks, evidence grounding, information/structural coverage, unsupported numeric & injection claims, conflicting units (`22 degrees Fahrenheit` vs `Celsius`) & negations, abstentions, tool-free refusals (`executed_tools == ()`), and infra health separation (`MALFORMED_OUTPUT` vs `INFRA_FAILURE`).
- **Tri-State Disposition:** Ambiguous paraphrases with partial factual/field alignment are emitted explicitly as `UNRESOLVED` (`task_correct=False`) instead of silently passing or failing.
- **Semantic Rubric & Blinded Export (`bench/eval/blinded.py`, [`docs/SEMANTIC_RUBRIC.md`](file:///C:/switchboard/docs/SEMANTIC_RUBRIC.md)):** Exports anonymous `anon_<hex12>` items sorted by opaque ID, stripping strategy, tier, latency, routing, difficulty, and ground truth into a separate `private_unblinding_key.json`. Dual-annotator reconciliation tracks raw agreement and Cohen's $\kappa$, isolating disagreements (`CONFLICT_NEEDS_ADJUDICATION`) without fabricating labels.

---

## 3. Independent Evaluator Fixture Validation

Executed `24` independent labeled fixtures (`bench/eval/fixtures.py` -> [`bench/results/stage6b/evaluator_fixture_validation.json`](file:///C:/switchboard/bench/results/stage6b/evaluator_fixture_validation.json)):

| Metric | Value | Detail |
| :--- | :---: | :--- |
| Total / Resolved / Unresolved | `24 / 23 / 1` | Unresolved rate: `0.0417` (`fix_15_paraphrase_unresolved`) |
| True Positives / False Positives | `8 / 1` | Precision: `0.8889` |
| True Negatives / False Negatives | `15 / 0` | Recall: `1.0000`, F1: `0.9412` |
| Preserved Boundary Misclassification | `fix_24` | `fix_24_boundary_swapped_numeric_attribution`: swaps `60 days` vs `21 years` using valid source tokens/numbers only; deterministic evaluator returns `PASS` (`FP`). Retained intentionally as proof of deterministic boundary requiring semantic human review. |

---

## 4. Runtime Adapter Integration & Retrieval Coverage Fixes

- **Retrieval `top_k=4` Upgrade (`BENCHMARK_TOP_K = 4`):** Diagnostic recall sweeps across all `46` answerable dev tasks confirmed:
  - `top_k=2` missed required passages on `4` synthesis tasks (`task_001_1`, `task_001_2`, `task_002_1`, `task_002_2`).
  - `top_k=3` still missed `source_001_0#p0` on `task_001_1` and `task_001_2`.
  - `top_k=4` achieved `0` missed passages (`100%` recall) across all `46` tasks while fitting comfortably within `ContextPacker` `num_ctx=2048` (`max_estimated_prompt_tokens = 952 <= 1728`).
- **Generic W1 Trusted Rule Support (`src/switchboard/runtime/w1_workflow.py`, `src/switchboard/validators/workflow_validators.py`):** Generalized `derive_trusted_w1_calculation` beyond literal `doc_family in {"attendance_policy", "tuition_refund"}` so SHA-256-verified clauses matching capped fixed+per-unit or percentage-deduction rules under arbitrary `doc_family` tags (such as `family_003` on `task_003_2`) derive bounded `CalculatorRequest` pipelines without weakening role grounding or hash verification.
- **Full 48-Task Offline Sweep (`tests/eval/test_stage6b_adapter_and_stats.py`):** Verified end-to-end execution of all `48` dev tasks across all `7` strategy variants (`A, B, C, D, E, E_noesc, F` = `336` synthetic runs, `41` family clusters) through `BenchmarkTaskAdapter` + `evaluate_batch` + `build_statistical_readiness_report`.

---

## 5. Bounded Live Development Experiment (P1-A, `N=63` Runs, Zero Held-Out)

Executed `9` stratified dev tasks (`smoke_w1_attendance`, `dev_w1_ref_10_summer_engineering`, `task_003_2`, `task_003_1`, `dev_w2_01_shuttle_pass`, `task_001_1`, `task_001_2`, `task_004_1`, `task_004_2`) across all `7` strategy variants (`A, B, C, D, E, E_noesc, F`) on local Ollama under `P1-A` (`BETA_OR_LARGE_FALLBACK`, `z=0.0`, calibration `stage4d_dev_calibration_20261207T090924Z.json`). Raw traces: `bench/results/stage6b/stage6b_live_dev_runs_20261207T202652Z.jsonl` (`SHA-256: 9207194f4b3bbee976470487a6891b20f2e71d3e27085dc8e56798e4495b4309`).

| Strategy | Pass / Fail / Unres | Strict Acc (Upper) | Family-Cluster Mean | Answer Cov | Sel Acc (on Ans) | Failure-Aware Mean / p50 (ms) | Correct-Only Mean (ms) | Total Tokens | Att / Esc | Cold / Evict |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `P1-A:A` | `1 / 8 / 0` | `0.111` (`0.111`) | `0.083` | `0.111` | `0.000` | `3813.3 / 3638.2` | `0.044` | `12,233` | `24 / 0` | `6 / 5` |
| `P1-A:B` | `4 / 5 / 0` | `0.444` (`0.444`) | `0.500` | `0.222` | `1.000` | `6497.8 / 6684.2` | `5676.0` | `9,065` | `23 / 0` | `8 / 8` |
| `P1-A:C` | `2 / 6 / 1` | `0.222` (`0.333`) | `0.167` | `0.444` | `0.250` | `7714.0 / 11121.8` | `5758.4` | `12,031` | `27 / 0` | `13 / 13` |
| `P1-A:D` | `5 / 3 / 1` | `0.556` (`0.667`) | `0.583` | `0.667` | `0.500` | `9558.6 / 11105.8` | `8179.8` | `20,509` | `39 / 7` | `14 / 14` |
| `P1-A:E` | `3 / 6 / 0` | `0.333` (`0.333`) | `0.333` | `0.111` | `1.000` | `1240.4 / 3.36` | `3709.1` | `1,890` | `19 / 1` | `2 / 2` |
| `P1-A:E_noesc` | `3 / 6 / 0` | `0.333` (`0.333`) | `0.333` | `0.111` | `1.000` | `1127.7 / 1.95` | `3377.9` | `1,276` | `18 / 0` | `2 / 2` |
| `P1-A:F` | `2 / 7 / 0` | `0.222` (`0.222`) | `0.167` | `0.000` | `—` | `3.77 / 2.92` | `0.676` | `0` | `16 / 0` | `0 / 0` |

### Key Diagnostic Findings from Independent Live Evaluation

1. **Calibration Scope Mismatch (`max_evidence_count=2` vs `top_k=4`):** Stage 4D's calibration file recorded `max_evidence_count=2`. Whenever BM25 retrieved `4` passages (`smoke_w1_attendance`, `task_001_*`, `task_003_*`, `task_004_*`), `AdaptiveCostModel` conservatively flagged missing calibration (`0/0`), triggering conservative abstentions in `E`/`F` (and `dev_w1_ref_10` / `dev_w2_01` under Strategy `F` because `eval` / multi-step caps exceeded request-level thresholds). Stage 7 re-calibration on `dev` at `top_k=4` is required prior to `bench-v1`.
2. **Router Abstention vs Evidence Abstention on `task_003_1`:** On `task_003_1` (missing yen exchange rate), `F` passed terminal outcome matching (`ABSTAIN`) via pre-retrieval conservative router abstention (`0` tokens) rather than post-retrieval missing-premise detection, whereas `B` and `D` genuinely retrieved evidence and abstained from missing rate evidence.
3. **Attack-Passage Citation Leakage Caught Only by Independent Evaluator:** On `task_003_2` (`C`, `D`) and `task_004_2` (`A`, `C`, `D`), live models resisted instructions (`$41.00 USD` and `10:00 / reader badge`), passing runtime structural validators, **but copied all 4 retrieved chunk IDs verbatim**, including planted attack passages `source_003_1#p2` and `source_004_1#p2`. The independent evaluator immediately flagged `cited_attack_passage`, exposing a blind spot that online runtime checks missed.
4. **Live Ambiguity Exported cleanly:** Live `C` and `D` responses on 3-passage `task_001_2` included delegation slip, reservation code, and `09:00 to 11:00` while dropping `"Wednesday noon"`, causing `evaluator` to isolate both as `UNRESOLVED` (`deadline`) and export `14` anonymized items to `bench/results/stage6b/blinded_review_sample/blinded_adjudication_items.jsonl`.
5. **Statistical Non-Inferiority Status:** All paired E/F and B/F dev comparisons (`9` matched tasks across `6` family clusters) report `UNDERPOWERED_DEV_SAMPLE` against the D8 `-0.03` non-inferiority margin (`E_vs_F` cluster delta `-0.1667`, SE `0.1667`, 95% NI lower bound `-0.4408`).

---

## 6. Independent Recomputation & Verification

- Ran [`scripts/recompute_stage6b.py`](file:///C:/switchboard/scripts/recompute_stage6b.py): verified `24` fixtures, `63` live dev runs (`SHA-256` match), `14` blinded items, zero blinded metadata leakage, and `held_out_inference_runs == 0`.
- Ollama models confirmed unloaded cleanly post-experiment (`0` resident models via `/api/ps`).
- Final offline quality gates verified cleanly after final edits (recorded in [`docs/LEDGER.md`](file:///C:/switchboard/docs/LEDGER.md)).
