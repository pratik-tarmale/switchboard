# Switchboard v3 — Stage 3A–3C Completion Report (`STAGE_3_REPORT.md`)

**Date:** 2026-12-06 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)  
**Audit base:** `ad25482` (Stage 3B). Stage 3C audited and prepared for a separate commit on 2026-12-06.  
**Scope Status:** **Stages 3A → 3B → 3C Complete (`Strategies A, B, C, D`).** Adaptive routing (`Strategies E, F`), SQLite checkpointing/resume, and the final frozen benchmark dataset have not begun. Stage 3C live numbers are **development smoke evidence**, not final statistical benchmarks.

---

## 1. Stage 3 Milestone & Commit History

| Stage | Commit / Status | Summary |
|---|---|---|
| **Stage 2E–2F** | `e72d29f` | Combined commit after resolving `.git/index.lock` sandbox permission (`BypassSandbox: true`; 2E/2F refactored shared files in place), W2 pipeline, unified `pipeline.py`, CLI, `response_format="json"` eval |
| **Stage 3A** | `d968949` | Typed routing interface (`router/contracts.py`), Strategies A, B, C (`router/strategies.py`), immutable `MappingProxyType` rules + runtime identity checks (`ADR-0015`) |
| **Stage 3B** | `ad25482` | Strategy D bounded cascade (`CascadeRouter`), `ESCALATION_ELIGIBLE_CATEGORIES`, `ESCALATION_PENDING` loop, multi-attempt telemetry preservation (`ADR-0016`) |
| **Stage 3C** | *Uncommitted atop `ad25482`* | Matched live development smoke validation across Strategies `A–D` under `P1-A` & `P1-B` (`stage3c_*_20261206T100340Z.*`), resource/eviction overhead telemetry, `STAGE_3_REPORT.md` |

---

## 2. Routing Architecture (`Strategies A–D`)

- **Strategy A (`FixedSmallRouter`):** Fixed `ModelTier.SMALL` (`qwen2.5:1.5b-instruct-q4_K_M`) for all LLM steps.
- **Strategy B (`FixedLargeRouter`):** Fixed `ModelTier.LARGE` (`qwen2.5:7b-instruct-q4_K_M`) for all LLM steps.
- **Strategy C (`StaticRuleRouter`):** Deterministic per-`StepKind` rules (`LLM_EXTRACT` -> `SMALL`, `LLM_DRAFT` -> `LARGE`, `LLM_QA` -> `SMALL`, `LLM_SUMMARY` -> `LARGE`) backed by immutable `StaticRoutingRuleSet`.
- **Strategy D (`CascadeRouter`):** Initially selects `SMALL`; allows at most `1` escalation per LLM step to `LARGE` (`ESCALATION_PENDING`) strictly on specification-approved validation failures (`schema_error`, `citation_error`, `factual_support_error`, `arithmetic_mismatch`). Never escalates policy denials (`REFUSE`), missing evidence (`ABSTAIN`), provenance hash mismatches (`hash_mismatch`), deterministic tools, or infrastructure failures (`TIMEOUT`, `MODEL_UNAVAILABLE`, `RESOURCE_GUARD_ABORT`, etc.).
- **Parity & Safety Controls:** All strategies reuse `SwitchboardWorkflowRunner`, identical DAG `plan_hash` (`max_attempts=2` on LLM steps, `default_max_attempts=7` W1 / `6` W2), `DeterministicBM25Retriever`, `ContextPacker` (`num_ctx=2048`, `response_format="json"`, `num_predict=192`), `SwitchboardStepValidator`, and `ResourceGuard`, with expected answers never exposed during execution.

---

## 3. Stage 3C Matched Live Development Results (`run_timestamp_utc: 20261206T100340Z`)

**Raw Artifacts:** [stage3c_routing_live_20261206T100340Z.jsonl](file:///C:/switchboard/bench/results/stage3c_routing_live_20261206T100340Z.jsonl), [stage3c_routing_summary_20261206T100340Z.json](file:///C:/switchboard/bench/results/stage3c_routing_summary_20261206T100340Z.json).  
**Matched Task Set (4 answerable `switchboard_dev_v1` tasks per block, 32 total runs):**
`w1_attendance` (`55.00`), `w1_tuition_refund` (`1750.00`), `w2_library` (`6` volumes / `14` days), `w2_compute_lab` (`4` hour blocks / `30` minutes).

### Per-(Regime, Strategy) Aggregates (Independently Recomputed from Raw JSONL)

| Regime | Strategy | `ANSWER` | Script `correct_count`* | Semantically Correct* | Mean Wall (ms) | p50 / Max Wall (ms) | Small / Large Calls | Escalations | Evictions / Cold Loads | Routing / ResourceGuard / Eviction (ms) | Eval Tokens |
|---|---|---|---|---|---|---|---|---|---|---|---:|
| `P1-A` | `A` | `0/4` | `0/4` | `0/4` | `2158.729` | `1420.043` / `5123.284` | `6 / 0` | `0` | `0 / 1` | `0.024 / 321.581 / 0.0` | `685` |
| `P1-A` | `B` | `4/4` | `3/4` | `4/4` | `4864.311` | `3448.140` / `9449.697` | `0 / 8` | `0` | `0 / 1` | `0.016 / 383.381 / 0.0` | `554` |
| `P1-A` | `C` | `1/4` | `1/4` | `1/4` | `6615.822` | `7335.642` / `11082.358` | `4 / 2` | `0` | `4 / 5` | `0.030 / 584.960 / 450.901` | `517` |
| `P1-A` | `D` | `4/4` | `3/4` | `4/4` | `13483.716` | `12110.003` / `18249.416` | `8 / 4` | `4` | `8 / 9` | `0.040 / 995.388 / 794.649` | `1208` |
| `P1-B` | `A` | `0/4` | `0/4` | `0/4` | `1936.861` | `1389.013` / `4310.038` | `6 / 0` | `0` | `0 / 1` | `0.009 / 335.831 / 0.0` | `685` |
| `P1-B` | `B` | `4/4` | `3/4` | `4/4` | `5535.062` | `3584.360` / `11549.349` | `0 / 8` | `0` | `0 / 1` | `0.035 / 440.894 / 0.0` | `554` |
| `P1-B` | `C` | `2/4` | `2/4` | `2/4` | `3921.900` | `1960.395` / `11016.324` | `4 / 2` | `0` | `0 / 2` | `0.036 / 379.139 / 0.0` | `537` |
| `P1-B` | `D` | `4/4` | `3/4` | `4/4` | `5447.530` | `3466.050` / `12849.369` | `8 / 3` | `3` | `0 / 2` | `0.043 / 665.151 / 0.0` | `1099` |

\* **Audit Note on `w2_compute_lab` Post-Run Check:** In all four `B` and `D` runs (`P1-A:B`, `P1-A:D`, `P1-B:B`, `P1-B:D`), the `7B` model produced the exact grounded answer (`"GPU workstations may be reserved for 4 hour blocks via the campus scheduler. Idle sessions exceeding 30 minutes are reclaimed automatically."`). The preserved `20261206T100340Z` summary recorded `task_correct=False` solely because Python's `str(Decimal("30").normalize())` produces `"3E+1"` instead of `"30"`. Historical artifacts were preserved unmodified, and `bench/runner/run_stage3c_live_eval.py` was fixed afterward to compare normalized `Decimal` values directly.

### Key Empirical Observations (Smoke Evidence)

1. **Swap Penalty Under `P1-A` vs Coexistence Under `P1-B`:**
   - Under `P1-A` (`SINGLE_MODEL`), Strategy `D` achieved `4/4` `ANSWER` via `4` escalations (`8` evictions, `9` cold loads, `794.649 ms` eviction overhead) at **`13,483.716 ms` mean** — **`2.77x` slower** than Strategy `B` (`4,864.311 ms`). Even Strategy `C` (`6,615.822 ms` mean, `4` evictions) was slower than `B`.
   - Under `P1-B` (`SIMULTANEOUS` coexistence in 8 GiB VRAM), evictions dropped to **`0`** (`0.0 ms` eviction cost), cutting Strategy `D`'s mean wall time by `2.47x` (`13,483.716 ms -> 5,447.530 ms`), matching Strategy `B` (`5,535.062 ms`) while solving `w1_tuition_refund` purely on `1.5B` in **`2,008.650 ms`** (`esc=0` vs `B`'s `3,711.762 ms`).
2. **Failure Category Distribution Observed Live:**
   - `SMALL` (`1.5B`) failed consistently on `w2_*` `[schema_error]` (`claimed_numbers` prose strings such as `'6 general circulation volumes'` and `'4 hour blocks'`), on `w1_attendance` `[arithmetic_mismatch]` (`100.00` vs `55.00`), and once on `w1_tuition_refund` (`num_predict=192` JSON truncation `MALFORMED_JSON_OBJECT`), all cleanly caught without repair and escalated by `D` (`1.5B` succeeded once on `w1_tuition_refund` under `P1-B:D`).
   - Under `P1-A:C`, `7B` failed `w1_tuition_refund` at `draft_letter` (`[arithmetic_mismatch] letter_text does not state computed final_amount (1750.00)`).
3. **Residency & Cleanup Verification:**
   - All `8` pre-block cleanups and `final_cleanup` left `approved_resident=[]` (`unrelated_preserved=[]`); postflight VRAM returned to `7,795 / 8,188 MiB` free (`162 MiB` used); preflight RAM was `3,270,742,016 B` avail (`80%` load) and postflight RAM was `3,784,519,680 B` avail (`77%` load).
4. **Routing & Resource Overhead:** Routing overhead stayed `0.009–0.043 ms` per 4-task block (~`3–5 µs` per routing decision), cleanly separated from `ResourceGuard` (`321.581–995.388 ms` per block) and eviction overhead.

---

## 4. Stage 3A–3C Checklist & Limitations

- [x] **3A:** Typed `StepRouter`, Strategies A/B/C, audit fixes, separate commit `d968949` (`ADR-0015`).
- [x] **3B:** Strategy D (`CascadeRouter`), bounded `ESCALATION_PENDING` loop, audit fixes, separate commit `ad25482` (`ADR-0016`).
- [x] **3C:** Matched 32-run live smoke evaluation (`P1-A` & `P1-B`, Strategies `A–D`) preserved in unique artifacts, recomputed cleanly, with `STAGE_3_REPORT.md` & `LEDGER.md`.
- **Limitations:** Sample size is small (`4` matched dev tasks per block; development smoke evidence only, zero CIs or formal benchmark inference); `Strategies E` & `F`, SQLite checkpointing/resume, and the frozen benchmark dataset remain out of scope and unimplemented.

## 5. Codex handover audit (2026-12-06 IST)

`uv run python -m bench.runner.audit_stage3c` verified 32 unique matched runs,
per-task plan/corpus parity, raw/summary equality and exact aggregate reproduction.
The separate `bench/results/stage3c_corrected_scoring_v1.json` retains run measurements
and records four corrected score flags (all B/D compute-lab runs). This is offline
re-scoring, not a new live experiment or semantic rubric assessment. Historical
JSONL and summary bytes remain unchanged; the SHA-256 manifest covers all 17 original
result artifacts and the specification.

Initial failed runner attempt: the handover requests this be recorded, but the
repository contains no preserved command, timestamp, traceback or partial Stage 3C
artifact for that attempt. Its cause and any executed calls are **unknown**. The
successful 32-run evidence does not prove no earlier calls occurred. No details
have been reconstructed or fabricated. This provenance gap remains a limitation.

Five gates passed: `uv sync --locked` (24 packages), `uv run ruff check .`,
`uv run ruff format --check .` (83 files), `uv run mypy src` (30 source files),
`uv run pytest -q -rs` (**166 passed, 3 skipped**, 0.56s). Ten new evaluator
regressions cover Decimal powers of ten, equivalent decimals, wrong values,
missing citations/key points, non-ANSWER outcomes and strict W1 amounts.
`uv run python scripts/verify_evidence.py` passed 18 SHA-256 entries, 16 historical
HEAD blobs and 109 file credential-pattern scans. Pattern scanning is not a proof
that every possible secret format is absent. No live inference was run in this audit.
