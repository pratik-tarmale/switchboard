# ADR-0020: Development-only calibration and bounded E/F live evaluation

**Status:** Uncommitted for review (Stage 4D)
**Date:** 2026-12-07 (IST)
**Base:** `2cda448` (Stage 4C)

## Context

Stage 4A (`5fbdabc`), Stage 4B (`a97e248`), and Stage 4C (`2cda448`) established the shared `AdaptiveCostModel`, step-level Strategy `E` (`AdaptiveStepRouter`), and request-level Strategy `F` (`AdaptiveRequestRouter`). Stage 4D empirically calibrates E and F from development tasks only, audits causal `E`/`F` prompt parity, and evaluates matched live execution under `P1-A` and `P1-B` against Stage 3C `A–D` baseline smoke runs.

## Decision

### 1. Development-Only Calibration Pipeline & Leakage Guards (`router/calibration.py`, `bench/dev_calibration/dataset.py`)

- **Strict `split="dev"` & non-held-out isolation:**
  - `DevCalibrationEpisode` and `DevCalibrationArtifact` reject any `split != "dev"`, reject identifiers containing held-out markers (`held_out`, `heldout`, `bench_test`), reject duplicate `(task_id, step_id, tier, after_small_failure)` repeated runs, and enforce conditional `after_small_failure=True` target isolation (`ModelTier.LARGE` only).
  - `build_dev_calibration_tasks()` creates `36` independent synthetic development tasks (`18` `W1` across attendance & tuition refund variants + `18` `W2` across distinct operational handbooks) strictly within `D6`'s `~48`-task dev split limit (`40/60`), **disjoint** from both the `4` Stage 3C `switchboard_dev_v1` smoke tasks and any future `held_out` families.
- **Unconditional vs conditional independence:**
  - Calibration executes Strategy `D` (`SMALL` unconditional attempts + `LARGE` conditional attempts strictly following eligible `SMALL` failures) alongside Strategy `B` (`LARGE` unconditional attempts across all 36 dev tasks), recording `prompt_tokens` via `estimate_tokens(...)` (matching routing-time units) and strictly separating infrastructure aborts (`att.error is not None`) from model capability counts.
- **Preserved distinction between measured inputs and policy assumptions:**
  - `DevCalibrationArtifact` pairs raw Stage 0 `P1` measured timings and empirical dev sample counts/Wilson 95% intervals (`_probability`) with an explicit `distinction_note` identifying policy assumptions (`100.0 ms` per `ResourceGuard` check, `200.0 ms` dual switch check, decode output cap `192`, provisional `0.8` Wilson lower-bound threshold — never relaxed).
- **Shared artifact loading (`cli.py`):**
  - `load_quality_calibrations(...)` validates `DevCalibrationArtifact` JSON files identically for `--strategy E` (including matched `--max-escalations 0` `E_noesc`) and `--strategy F`.

### 2. Audit Fixes & Causal Context Parity (`runtime/state_machine.py`)

- **Downstream causal prompt bound for Strategy `F`:** Instead of setting ungenerated Step 2 prompt estimates to `None` (`1792` full available context), Strategy `F` computes `min(HARDWARE_VALIDATED_MAX_CTX - out_cap - 64, preview_prompt_tokens + out_cap + 64)` causally from Step 1's actual packed retrieval prompt (`825` W1 / `714` W2) and output cap (`192`), eliminating out-of-scope calibration artifacts mismatch without oracle peeking.
- **Infrastructure abort separation in calibration:** `run_stage4d_calibration.py` unloads approved models between Phases `D` and `B` (`[]`) and excludes `att.error is not None` (`RESOURCE_GUARD_ABORT` etc.) from model quality denominators rather than miscounting host resource pressure as model errors (preserving initial contaminated attempt `20261207T085105Z` separately for provenance).

### 3. Structural Findings from Empirical Calibration (`20261207T090924Z`)

1. **No probability fabrication or threshold relaxation:** Under `n = 18` tasks per workflow (`top_k = 2`, `StepComplexity.COMPLEX`), only `(llm_extract, complex, large, cond=False)` (`18/18`, Wilson `CI=[0.824, 1.000]`) met `>= 0.80`; `(llm_draft, large)` (`14/18 -> 0.548`), `(llm_qa, large)` (`17/18 -> 0.742`), and all `SMALL` cells (`14/18` extract, `2/18` draft, `4/18` qa, `15/17` summary) fell below `0.80`.
2. **Collapse & conservative abstention:** Consequently, live matched runs exhibited `LARGE`-only selection on W1 Step 1 (`E` and `E_noesc`, `0` `SMALL` calls) followed by conservative `ABSTAIN` on W1 Step 2 and W2 Step 1, and `8/8` `ABSTAIN` (`0` LLM calls) under `F` (especially since a 2-step union bound `2*L - 1 >= 0.80` requires `L >= 0.90`, needing `n >= 35` 100%-accurate tasks per workflow — exceeding `D6`'s 48-task total dev budget).

## Boundaries & Deferred Scope

- No held-out benchmark tasks (`bench-v1`), SQLite checkpointing/resume, or learned router (`H4`) implemented in Stage 4D.
