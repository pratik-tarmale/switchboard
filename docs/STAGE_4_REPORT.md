# Switchboard v3 — Stage 4A–4D Completion Report (`STAGE_4_REPORT.md`)

**Date:** 2026-12-07 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)  
**Scope Status:** **Stages 4A (`5fbdabc`) → 4B (`a97e248`) → 4C (`2cda448`) → 4D (uncommitted for review).** Held-out benchmark tasks (`bench-v1`), SQLite checkpointing/resume, learned routing (`H4`), and deployment site/UI remain deferred. Stage 4D calibration and live numbers are **development-only evidence**, strictly zero held-out tasks.

---

## 1. Stage 4 Commit History & Deliverables

| Stage | Commit / Status | Summary |
|---|---|---|
| **Stage 4A** | `5fbdabc` | Shared label-blind routing features (`router/features.py`), Stage 0 `P1` cost model (`router/cost_model.py`, `AdaptiveCostModel`, Wilson 95% intervals, `estimate_request`), `ADR-0017`, `192` offline tests |
| **Stage 4B** | `a97e248` | Strategy `E` (`AdaptiveStepRouter`, `observe_approved_residency`), bounded escalation `SMALL -> LARGE`, conservative halts (`ABSTAIN`/`FAILED`), audit fixes (prompt clamping & `probe_ns` telemetry), `ADR-0018`, `203` tests |
| **Stage 4C** | `2cda448` | Strategy `F` (`AdaptiveRequestRouter`, D1 matched request-level baseline, `estimate_request` non-double-counted reuse, unified CLI `--calibration-json`), audit fix (`escalation_budget == 0`), `ADR-0019`, `211` tests |
| **Stage 4D** | *Uncommitted atop `2cda448`* | Development-only `36`-task calibration pipeline (`router/calibration.py`, `bench/dev_calibration/dataset.py`), causal Step 2 prompt bound parity fix, bounded live `E`/`E_noesc`/`F` validation (`P1-A` & `P1-B`), `ADR-0020`, `STAGE_4_REPORT.md` |

---

## 2. E/F Fairness, D1 Alignment & Escalation Asymmetry Audit

- **Shared infrastructure across `A–F`:** Identical DAG definitions (`W1`/`W2`), BM25 retrieval (`switchboard_dev_v1`, `top_k=2`), `ContextPacker` prompts (`num_ctx=2048`, `num_predict=192`, `response_format="json"`, `temperature=0.0`, `seed=42`, `keep_alive="5m"`), `SwitchboardStepValidator`, `ResourceGuard`, and cumulative attempt/latency budgets.
- **Unavoidable `E` vs `F` differences (`D1`):**
  1. **Decision unit:** Strategy `E` routes independently per LLM step; Strategy `F` selects one tier for all mandatory LLM steps before Step 1 runs.
  2. **Escalation asymmetry:** Strategy `E` permits bounded single-step `SMALL -> LARGE` escalation on approved validation failures (`schema_error`, `citation_error`, `factual_support_error`, `arithmetic_mismatch`), whereas Strategy `F` commits strictly to a single tier across the request (`allows_cascade_escalation=False`). Stage 4D explicitly runs **`E_noesc`** (`--strategy E --max-escalations 0`) alongside `E` and `F` to isolate step-level vs request-level granularity without escalation confounding.
  3. **Causal downstream context bound:** Stage 4D fixed Strategy `F`'s upfront Step 2 prompt estimate from `None` (`1792` full context) to the causal packed bound `min(1792, step1_tokens + 192 + 64)` (`1081` W1 / `970` W2), preventing out-of-scope calibration mismatch (`max_prompt_tokens ~ 1150`) without peeking at ungenerated outputs.

---

## 3. Development-Only Live Calibration (`36` Independent `split="dev"` Tasks)

**Methodology & Provenance:**
- **Tasks:** `36` independent synthetic development tasks (`18` `W1` across attendance/tuition variants + `18` `W2` across operational handbooks) in [bench/dev_calibration/dataset.py](file:///C:/switchboard/bench/dev_calibration/dataset.py), **disjoint** from both the `4` `switchboard_dev_v1` smoke tasks and future held-out families, complying with D6's `<= 48` dev budget.
- **Initial contaminated calibration run (`20261207T085105Z`, preserved):** During Phase `B` (`P1-B` keeping `1.5B` loaded beside `7B`), tasks `28–36` aborted via `ResourceGuard` (`138–272 ms`, `VRAM=1885 MiB`, `RAM=2.47 GB`). Preserved unmodified as provenance; `run_stage4d_calibration.py` was fixed to unload `1.5B` between Phases `D` and `B` and exclude `att.error is not None` infrastructure aborts from model failure counts.
- **Clean calibration artifact (`20261207T090924Z`):** [stage4d_dev_calibration_episodes_20261207T090924Z.jsonl](file:///C:/switchboard/bench/results/stage4d_dev_calibration_episodes_20261207T090924Z.jsonl) and [stage4d_dev_calibration_20261207T090924Z.json](file:///C:/switchboard/bench/results/stage4d_dev_calibration_20261207T090924Z.json) (`178` step episodes, `VRAM=7594 MiB`, `RAM=4.92 GB`, post-cleanup `[]`, `0` infra aborts).

### Calibrated Quality Cells (`StepComplexity.COMPLEX`, `top_k=2`, Threshold Policy `0.80`)

| StepKind | Tier | Conditional (`after_small_failure`) | `n` | `k` (Success) | `elig_fail` | Empirical Mean | Wilson 95% CI `[low, high]` | Meets `>= 0.80` |
|---|---|---|---:|---:|---:|---:|---:|---|
| `llm_extract` | `small` | `False` | `18` | `14` | `4` | `0.778` | `[0.548, 0.910]` | `False` |
| `llm_extract` | `large` | `False` | `18` | `18` | `0` | `1.000` | `[0.824, 1.000]` | **`True`** |
| `llm_extract` | `large` | `True` | `4` | `4` | `0` | `1.000` | `[0.510, 1.000]` | `False` |
| `llm_draft` | `small` | `False` | `18` | `2` | `16` | `0.111` | `[0.031, 0.328]` | `False` |
| `llm_draft` | `large` | `False` | `18` | `14` | `4` | `0.778` | `[0.548, 0.910]` | `False` |
| `llm_draft` | `large` | `True` | `16` | `11` | `5` | `0.688` | `[0.444, 0.858]` | `False` |
| `llm_qa` | `small` | `False` | `18` | `4` | `14` | `0.222` | `[0.090, 0.452]` | `False` |
| `llm_qa` | `large` | `False` | `18` | `17` | `1` | `0.944` | `[0.742, 0.990]` | `False` |
| `llm_qa` | `large` | `True` | `14` | `13` | `1` | `0.929` | `[0.685, 0.987]` | `False` |
| `llm_summary` | `small` | `False` | `17` | `15` | `2` | `0.882` | `[0.657, 0.967]` | `False` |
| `llm_summary` | `large` | `False` | `17` | `14` | `3` | `0.824` | `[0.590, 0.938]` | `False` |
| `llm_summary` | `large` | `True` | `2` | `1` | `1` | `0.500` | `[0.095, 0.905]` | `False` |

**Measured Timings vs Cost Assumptions:** Timing rates use Stage 0 `P1` medians from `stage0_summary.json` (`unload_ms=42.9` HTTP max). Assumed unmeasured policy costs remain `100.0 ms` per `ResourceGuard` check (`200.0 ms` dual switch), decode cap `192`, and provisional `0.80` threshold.

---

## 4. Matched Bounded Live Validation (`E` vs `E_noesc` vs `F` under `P1-A` & `P1-B`)

**Raw Artifacts:** [stage4d_ef_live_20261207T091716Z.jsonl](file:///C:/switchboard/bench/results/stage4d_ef_live_20261207T091716Z.jsonl), [stage4d_ef_summary_20261207T091716Z.json](file:///C:/switchboard/bench/results/stage4d_ef_summary_20261207T091716Z.json) (`24` runs, `4` matched `switchboard_dev_v1` tasks per block, `top_k=2`, `response_format="json"`, post-cleanup `[]`, `VRAM=7594 MiB`, `RAM=5.45 GB`). Independently verified 100% equality between raw JSONL recomputation and summary aggregates.

### Stage 4D Live E/F Results vs Stage 3C Matched A–D Reference (`stage3c_corrected_scoring_v1.json`)

| Regime | Strategy | Runs | `ANSWER` / `ABSTAIN` / `FAILED` | Correct | Mean Wall (ms) | Pred. Expected (ms) | Small / Large Calls | Escalations / Evictions / Cold | Routing / Guard / Evict (ms) | Diversity? |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---|
| `P1-A` | `A` *(S3C)* | `4` | `0 / 0 / 4` | `0/4` | `2158.729` | *n/a* | `6 / 0` | `0 / 0 / 1` | `0.024 / 321.581 / 0.0` | Fixed Small |
| `P1-A` | `B` *(S3C)* | `4` | `4 / 0 / 0` | `4/4` | `4864.311` | *n/a* | `0 / 8` | `0 / 0 / 1` | `0.016 / 383.381 / 0.0` | Fixed Large |
| `P1-A` | `C` *(S3C)* | `4` | `1 / 0 / 3` | `1/4` | `6615.822` | *n/a* | `4 / 2` | `0 / 4 / 5` | `0.030 / 584.960 / 450.901` | Static Mixed |
| `P1-A` | `D` *(S3C)* | `4` | `4 / 0 / 0` | `4/4` | `13483.716` | *n/a* | `8 / 4` | `4 / 8 / 9` | `0.040 / 995.388 / 794.649` | Cascade |
| `P1-A` | **`E`** *(S4D)* | `4` | `0 / 4 / 0` | `0/4` | `1868.196` | `6288.896` *(2 W1 steps)* | `0 / 2` | `0 / 0 / 1` | `28.759 / 106.431 / 0.0` | **Large-only + Abstain** |
| `P1-A` | **`E_noesc`** *(S4D)* | `4` | `0 / 4 / 0` | `0/4` | `2042.059` | `6288.896` *(2 W1 steps)* | `0 / 2` | `0 / 0 / 1` | `2.081 / 116.930 / 0.0` | **Large-only + Abstain** |
| `P1-A` | **`F`** *(S4D)* | `4` | `0 / 4 / 0` | `0/4` | `5.854` | `None` *(abstained)* | `0 / 0` | `0 / 0 / 0` | `0.0 / 0.0 / 0.0` | **Abstained upfront** |
| `P1-B` | `B` *(S3C)* | `4` | `4 / 0 / 0` | `4/4` | `5535.062` | *n/a* | `0 / 8` | `0 / 0 / 1` | `0.035 / 440.894 / 0.0` | Fixed Large |
| `P1-B` | `D` *(S3C)* | `4` | `4 / 0 / 0` | `4/4` | `5447.530` | *n/a* | `8 / 3` | `3 / 0 / 2` | `0.043 / 665.151 / 0.0` | Cascade |
| `P1-B` | **`E`** *(S4D)* | `4` | `0 / 4 / 0` | `0/4` | `2066.840` | `6288.896` *(2 W1 steps)* | `0 / 2` | `0 / 0 / 1` | `17.509 / 120.698 / 0.0` | **Large-only + Abstain** |
| `P1-B` | **`E_noesc`** *(S4D)* | `4` | `0 / 4 / 0` | `0/4` | `1967.835` | `6288.896` *(2 W1 steps)* | `0 / 2` | `0 / 0 / 1` | `3.966 / 106.386 / 0.0` | **Large-only + Abstain** |
| `P1-B` | **`F`** *(S4D)* | `4` | `0 / 4 / 0` | `0/4` | `7.274` | `None` *(abstained)* | `0 / 0` | `0 / 0 / 0` | `0.0 / 0.0 / 0.0` | **Abstained upfront** |

*(Note: Stage 3C `P1-B:A` (`0/4`, `1936.861 ms`, `6/0` calls) and `P1-B:C` (`2/4`, `3921.900 ms`, `4/2` calls) are omitted only for table compactness; full rows remain in [STAGE_3_REPORT.md](file:///C:/switchboard/docs/STAGE_3_REPORT.md).)*

### Core Scientific & Routing Findings

1. **Collapse to `LARGE`-only + Conservative `ABSTAIN` (Zero Fabricated Diversity):**
   - Neither `E` nor `F` exhibited `SMALL` + `LARGE` routing diversity (`small_llm_calls = 0`, `routing_diversity_present = False`) on this real empirical dev calibration.
   - `E` and `E_noesc` collapsed strictly to `LARGE` on `W1` Step 1 (`extract_thresholds`, `CI=[0.824, 1.000]`), then cleanly `ABSTAIN`ed at `W1` Step 2 (`draft_letter` `LARGE` `14/18 -> CI_lower=0.548 < 0.80`) and at `W2` Step 1 (`qa` `LARGE` `17/18 -> CI_lower=0.742 < 0.80`), avoiding hallucinated or under-certified generations.
   - Strategy `F` `ABSTAIN`ed on `8/8` runs (`5.85–7.27 ms` mean, `0` LLM calls): in addition to `draft`/`qa` falling below `0.80`, any 2-step union bound `2*L - 1 >= 0.80` requires `L >= 0.90` per step (`>= 35` 100%-accurate dev tasks per workflow, exceeding D6's 48-task total dev budget).
2. **Predicted vs Actual Latency Behavior:**
   - For the 2 executed `W1` `extract_thresholds` steps per `E`/`E_noesc` block (`1` cold load `8529.82 ms` predicted + `1` warm `4047.97 ms` predicted = `6288.90 ms` mean), actual latency (`~6.01–6.78 s` cold, `~1.45–1.50 s` warm) was `~2159–2554 ms` *faster* than predicted because short JSON extractions emitted ~60 tokens instead of filling the full `num_predict=192` decode cap (`3627 ms`).

---

## 5. Stage 4 Acceptance Checklist & Limitations

- [x] **4A (`5fbdabc`):** Audited cost formulas & fixed path portability; shared `AdaptiveCostModel` + `RoutingFeatures`; `192` tests.
- [x] **4B (`a97e248`):** Audited Stage 4A; implemented Strategy `E` (`AdaptiveStepRouter`); fixed prompt clamping & `probe_ns`; `203` tests.
- [x] **4C (`2cda448`):** Audited Stage 4B; implemented Strategy `F` (`AdaptiveRequestRouter`, D1 matched baseline); fixed `escalation_budget=0` propagation; `211` tests.
- [x] **4D (uncommitted):** Audited `E`/`F` fairness & fixed Strategy `F` causal Step 2 bound; built `split="dev"` `36`-task calibration pipeline with leakage guards & zero threshold relaxation; preserved initial resource-aborted calibration (`20261207T085105Z`) + clean calibration (`20261207T090924Z`); ran `24` live matched `E`/`E_noesc`/`F` evaluations (`20261207T091716Z`) with cleanup `[]`; independently recomputed aggregates; documented findings in `ADR-0020`, `STAGE_4_REPORT.md`, and `LEDGER.md`.
- **Limitations & Deferred Work:**
  - Under unrelaxed `0.80` Wilson 95% lower-bound policy and `n=18` dev tasks per workflow (`<= 48` D6 cap), neither `SMALL` nor `LARGE` certifies complete `W1`/`W2` pipelines end-to-end (`7B` failed `4/18` W1 `tuition_refund` drafts and `1/18` W2 QA, while `1.5B` failed `16/18` drafts and `14/18` QA). Improving prompt/model reliability or adopting calibrated preregistered bounds must happen explicitly before Stage 6 pre-registration rather than silently relaxing `0.80`.
  - Checkpointing/resume (`SQLite`), fault-injection tests, learned logistic router ablation (`H4`), and held-out benchmark runs remain unimplemented and deferred.
