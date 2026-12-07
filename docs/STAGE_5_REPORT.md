# Switchboard v3 — Stage 5 Checkpointing, Reliability & Fault-Injection Report (`STAGE_5_REPORT.md`)

**Date:** 2026-12-07 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (`Section 6`, `Section 7`, `Section 8`, `Section 9`, `Section 11`, `Section 13 A7`, `Appendix B`, `D10`)  
**Scope Status:** **Stage 5A (`7d8e93d`) → Stage 5B acceptance audit complete (uncommitted for review).** Held-out benchmark tasks (`bench-v1`), `PREREGISTRATION.md`, Fernet checkpoint encryption (`D10`), learned router ablation (`H4`), and static replay site deployment remain deferred.

---

## 1. Stage 5A Audit, Fixes & Checkpointing Guarantees (`7d8e93d`)

- **Schema & ADRs:** [ADR-0022](file:///C:/switchboard/docs/adr/0022-sqlite-workflow-checkpointing-and-recovery.md), [src/switchboard/storage/sqlite.py](file:///C:/switchboard/src/switchboard/storage/sqlite.py) (`switchboard.checkpoint.v1`), [tests/unit/test_sqlite_checkpointing.py](file:///C:/switchboard/tests/unit/test_sqlite_checkpointing.py) (`8` tests).
- **Transaction Boundaries:** Every state commit (`RUNNING` initial lock, post-step `SUCCEEDED`/`FAILED`, mid-step `ESCALATION_PENDING`, and final `COMPLETED`) runs inside one `BEGIN IMMEDIATE ... COMMIT` WAL transaction atomically updating `workflow_runs`, `workflow_steps`, `workflow_step_attempts`, cumulative counters/budgets, Strategy `F`'s `cached_request_tier`, `prior_elapsed_ns`, and a canonical SHA-256 `state_sha256` integrity digest.
- **Stage 5A Audit Hardening Included in `7d8e93d` + Backup Hygiene:**
  1. Upgraded SQLite WAL durability default from `PRAGMA synchronous=NORMAL` to **`PRAGMA synchronous=FULL`** (issuing `fsync` on WAL commits).
  2. Added **`CheckpointConcurrencyError`** with `SQLiteCheckpointStore.claim_run(...)` combining an in-process `(db_path, run_id)` registry and OS non-blocking advisory lock (`msvcrt.locking` on Windows; `fcntl.flock` on POSIX).
  3. Added `refusal_reason` identity verification on resume, `3`-epoch multi-crash budget tests, and excluded transient `*.run.lock` sidecars in [.gitignore](file:///C:/switchboard/.gitignore) alongside `*.db`, `*.db-wal`, `*.db-shm`, `*.sqlite`, `*.sqlite3`.
- **Process-Crash vs Power-Loss Guarantees:**
  - *Process crash (`kill -9` / `os._exit(137)` / `TerminateProcess`):* Every committed WAL transaction survives atomically; incomplete pre-commit writes roll back; `0` already-committed steps repeat on resume.
  - *Power loss / OS crash:* `PRAGMA synchronous=FULL` protects WAL commit frames at the SQLite boundary subject strictly to underlying OS/hardware storage write-barrier fidelity (cannot be claimed empirically without power-cut hardware testing).
  - *No unsupported exactly-once claim (Spec Appendix B):* Guarantees **zero duplicate commits** of already-committed steps and **at-least-once re-execution only for uncommitted in-flight steps** crashed before post-step `COMMIT`.

---

## 2. Stage 5B Methodology, Preserved Runs & Acceptance Audit Corrections

- **Code & Runners:** [ADR-0023](file:///C:/switchboard/docs/adr/0023-opt-in-fault-injection-and-recovery-benchmark.md), [fault_injection.py](file:///C:/switchboard/src/switchboard/runtime/fault_injection.py), [cli.py](file:///C:/switchboard/src/switchboard/cli.py), [test_stage5b_fault_injection.py](file:///C:/switchboard/tests/faults/test_stage5b_fault_injection.py) (`11` tests: Fault 1 `D`/`E`, Fault 2 real `os._exit(137)` + external `proc.kill()` + live OS concurrent-process `CheckpointConcurrencyError` + 3-epoch `ESCALATION_PENDING` subprocess recovery, Fault 3 `MODEL_UNAVAILABLE`/`TIMEOUT`, metric recomputation), [run_stage5b_fault_experiments.py](file:///C:/switchboard/bench/runner/run_stage5b_fault_experiments.py), and [run_stage5b_audit_supplement.py](file:///C:/switchboard/bench/runner/run_stage5b_audit_supplement.py).
- **Spec Section 6 Alignment Note (`Fault 3`):** Spec Section 6 states `model unavailable/timeout -> fallback if eligible, else FAILED`. Per `ADR-0016`/`ADR-0018`/`ADR-0023` and [state_machine.py](file:///C:/switchboard/src/switchboard/runtime/state_machine.py), infrastructure execution errors (`MODEL_UNAVAILABLE`, `TIMEOUT`, `TRANSPORT_ERROR`, `RESOURCE_GUARD_ABORT`) are explicitly *ineligible* for `SMALL -> LARGE` model escalation (which targets validation failures only and risks worsening local VRAM exhaustion), so Fault 3 deterministically follows the `"else FAILED"` branch (`0` escalations, upstream retrieval preserved).
- **Critical Denominator & Verification Bugs Identified During Acceptance Audit in Earlier `134620Z` Summary:**
  1. *Mixed Recovery Denominator:* In `134620Z`, `fault2_checkpoint_resume.recovery_wall_ms` recorded full Python CLI subprocess wall (`2448.198 ms` live, `780.854 ms` offline), whereas `fault2_restart_from_scratch.recovery_wall_ms` recorded in-process workflow wall excluding Python spinup (`2999.041 ms` live, `3.708 ms` offline). In the `141606Z` audit supplement, **both** matched denominators are reported cleanly (`total_inproc_wall_ms` vs `total_two_subproc_wall_ms`).
  2. *Heterogeneous Pooling (`n=1` per cell):* `134620Z` averaged `1` `W1/E/P1-B` run and `1` `W2/F/P1-A` run as `n=2` without `W1`/`W2` stratification or uncertainty bounds. `141606Z` separates cells strictly and runs **`n=3` matched repeats** per workflow/strategy/regime cell.
  3. *Ground-Truth vs Output-Parity Check:* `134620Z` checked only output equality on `W2` citations; `141606Z` independently checks exact ground truth (`W1`: `55.00`; `W2`: `{6, 14}` + non-empty verified citations & key points) across all runs.

### All Preserved Raw Artifacts (`106` Total Trials: `53` Offline, `53` Live)

1. **Initial Attempt (`20261207T134245Z`, `11` offline + `11` live; preserved untouched):**
   - [stage5b_offline_faults_20261207T134245Z.jsonl](file:///C:/switchboard/bench/results/stage5b_offline_faults_20261207T134245Z.jsonl), [stage5b_live_faults_20261207T134245Z.jsonl](file:///C:/switchboard/bench/results/stage5b_live_faults_20261207T134245Z.jsonl), [stage5b_summary_20261207T134245Z.json](file:///C:/switchboard/bench/results/stage5b_summary_20261207T134245Z.json).
   - Preserved negative trials: (a) `1/2` `live_ollama:fault2_uninterrupted_no_ckpt` (`w2_strategy_f_strict`) failed deterministically in `279.865 ms` via `ResourceGuard` (`Free GPU VRAM 3239 MiB < 4850 MiB for post_eviction_load`) during back-to-back `P1-B -> P1-A` transition without cooldown (causing `-7807.349 ms` confounded `no_ckpt -> with_ckpt` cold/fail skew); (b) `live_ollama:fault1_malformed_json_escalation` reached `ANSWER` (`55.00`, `8061.317 ms`, `total_escalations=2`), marked `recovery_success=False` (`0/1`) by the initial `total_escalations == 1` runner assertion when `draft_letter` naturally escalated a second time under `D`.
2. **Clean Baseline Run (`20261207T134620Z`, `11` offline + `11` live; preserved untouched):**
   - [stage5b_offline_faults_20261207T134620Z.jsonl](file:///C:/switchboard/bench/results/stage5b_offline_faults_20261207T134620Z.jsonl), [stage5b_live_faults_20261207T134620Z.jsonl](file:///C:/switchboard/bench/results/stage5b_live_faults_20261207T134620Z.jsonl), [stage5b_summary_20261207T134620Z.json](file:///C:/switchboard/bench/results/stage5b_summary_20261207T134620Z.json).
   - Summary: `+29.587 ms` (`W1 E`) and `+35.418 ms` (`W2 F`) warm checkpoint overhead; `2/2 ANSWER` Fault 2 live recovery (`3026.591 ms` vs `3821.716 ms`, `2957.139 ms` vs `4340.158 ms`), `1/1` live Fault 1 `ANSWER` (`7831.035 ms`), `2/2` Fault 3 `FAILED`. Because models were pre-warmed, `cold_load_count=0` and `eviction_count=0` in Fault 2 runs.
3. **Acceptance Audit Supplement (`20261207T141606Z`, `31` offline + `31` live):**
   - [stage5b_audit_offline_20261207T141606Z.jsonl](file:///C:/switchboard/bench/results/stage5b_audit_offline_20261207T141606Z.jsonl), [stage5b_audit_live_20261207T141606Z.jsonl](file:///C:/switchboard/bench/results/stage5b_audit_live_20261207T141606Z.jsonl), [stage5b_audit_summary_20261207T141606Z.json](file:///C:/switchboard/bench/results/stage5b_audit_summary_20261207T141606Z.json).
   - Post-run cleanup verified: `post_run_approved_residents = []`, GPU VRAM `153/8188 MiB` used, RAM load `75%`.

---

## 3. Matched Replicated Audit Results (`141606Z`, Independently Recomputed)

### 3.1 Matched `n=3` Fault 2 Matrix (Warm Residency, Separate by Cell)

| Mode & Cell (`n=3` matched pairs) | Condition | Correct (`n=3`) | In-Proc Total Wall (`mean ± sd`, ms) | Two-Subproc Total (`mean ± sd`, ms) | LLM Calls | Prompt / Eval Tokens | Repeated / Avoided |
|---|---|---:|---:|---:|---:|---:|---|
| `live_ollama` `W1 / E (z=0) / P1-B` | `uninterrupted_no_ckpt` | `3/3` | `2988.541 ± 20.521` | `3695.434 ± 105.136` *(1 proc)* | `6` | `3498 / 576` | `0 / 0` |
| `live_ollama` `W1 / E (z=0) / P1-B` | `uninterrupted_with_ckpt` | `3/3` | `3054.553 ± 14.949` | `3715.654 ± 107.862` *(1 proc)* | `6` | `3498 / 576` | `0 / 0` |
| `live_ollama` `W1 / E (z=0) / P1-B` | **`fault2_checkpoint_resume`** | **`3/3`** | **`3050.036 ± 29.144`** *(post `2284.561`)* | **`4210.215 ± 29.802`** *(2 proc)* | **`6`** | **`3498 / 576`** | **`0` rep / `3` avoided (`1947` tok)** |
| `live_ollama` `W1 / E (z=0) / P1-B` | `fault2_restart_from_scratch` | `3/3` | `3785.050 ± 116.976` *(rfs `3019.575`)* | `4954.217 ± 84.040` *(2 proc)* | `9` | `5151 / 870` | `6` rep / `0` avoided |
| `live_ollama` `W2 / F (strict) / P1-A` | `uninterrupted_no_ckpt` | `3/3` | `2867.990 ± 6.128` | `3490.255 ± 92.991` *(1 proc)* | `6` | `3006 / 378` | `0 / 0` |
| `live_ollama` `W2 / F (strict) / P1-A` | `uninterrupted_with_ckpt` | `3/3` | `2960.936 ± 37.245` | `3543.120 ± 44.592` *(1 proc)* | `6` | `3006 / 378` | `0 / 0` |
| `live_ollama` `W2 / F (strict) / P1-A` | **`fault2_checkpoint_resume`** | **`3/3`** | **`2949.850 ± 27.300`** *(post `1550.734`)* | **`4044.223 ± 51.260`** *(2 proc)* | **`6`** | **`3006 / 378`** | **`0` rep / `3` avoided (`1593` tok)** |
| `live_ollama` `W2 / F (strict) / P1-A` | `fault2_restart_from_scratch` | `3/3` | `4276.891 ± 28.781` *(rfs `2877.774`)* | `5426.271 ± 24.591` *(2 proc)* | `9` | `4419 / 558` | `6` rep / `0` avoided |
| `offline_mock` `W1 / E (z=0) / P1-B` | `with_ckpt` / `resume` / `rfs` | `3/3` each | `41.739` / `39.483` / `16.117` | `565.478` / `984.584` / `1018.843` | `6 / 6 / 9` | `768/384` vs `1152/576` | `0` vs `6` rep / `3` avoided (`576` tok) |
| `offline_mock` `W2 / F (strict) / P1-A` | `with_ckpt` / `resume` / `rfs` | `3/3` each | `42.039` / `36.418` / `18.157` | `526.190` / `1242.658` / `1095.034` | `6 / 6 / 9` | `768/384` vs `1152/576` | `0` vs `6` rep / `3` avoided (`576` tok) |

- **Matched Paired Differences & Exploratory 95% Student-t CIs (`n=3`, `t_{0.975,2} = 4.3027`):**
  - *WAL `synchronous=FULL` Checkpoint Overhead (`with_ckpt - no_ckpt`):*
    - Live `W1 E`: **`+66.012 ± 19.774 ms`** in-proc (`95% CI [+16.891, +115.133 ms]`; `2.21%`), subprocess `+20.220 ± 165.702 ms` (`[-391.410, +431.850 ms]`, dominated by Python CLI spawn variance).
    - Live `W2 F`: **`+92.946 ± 43.037 ms`** in-proc (`[-13.964, +199.856 ms]`; `3.24%`), subprocess `+52.865 ± 50.350 ms` (`[-72.212, +177.942 ms]`).
    - Offline mock: **`+38.945 ± 1.180 ms`** (`W1`) and **`+40.284 ± 8.195 ms`** (`W2`) in-proc.
  - *Checkpoint-Resume minus Restart-From-Scratch:*
    - Live `W1 E`: **`-735.014 ± 101.125 ms`** in-proc (`-19.42%`, `95% CI [-986.226, -483.802 ms]`); **`-744.002 ± 54.684 ms`** two-subprocess (`-15.02%`, `[-879.846, -608.158 ms]`); `3` LLM calls & `1947` tokens avoided.
    - Live `W2 F`: **`-1327.041 ± 21.299 ms`** in-proc (`-31.03%`, `[-1379.951, -1274.131 ms]`); **`-1382.048 ± 41.448 ms`** two-subprocess (`-25.47%`, `[-1485.012, -1279.084 ms]`); `3` LLM calls & `1593` tokens avoided; `3/3` Strategy `F` `large` tier preserved.
    - Offline mock *(boundary negative finding)*: checkpoint `fsync` makes `checkpoint_resume` **slower** than `restart_from_scratch` when inference is a `~2 ms` mock (`+23.366 ms` / `+144.97%` `W1`, `+18.261 ms` / `+100.57%` `W2` in-proc), proving checkpoint savings depend on non-trivial live inference/load cost outweighing `~40–93 ms` WAL commit cost.
- **Isolated Recovery Initialization Overhead (`141606Z`, `n=3` per cell):**
  - SQLite load + schema + SHA-256 verification: **`5.606 ± 0.532 ms`** (`W1 E` live), **`7.887 ± 0.542 ms`** (`W2 F` live), **`5.297–6.960 ms`** (offline).
  - Live `/api/ps` residency re-observation: **`3.034 ± 0.688 ms`** (`W1 E`), **`14.313 ± 10.714 ms`** (`W2 F`), **`0.038–0.043 ms`** (mock).
  - External Python CLI process bootstrap + store/corpus load + lock (`sub_resume - post_resume_inproc`): **`546.229 ± 21.191 ms`** (`W1 E`), **`535.362 ± 11.054 ms`** (`W2 F`).

### 3.2 Live Residency-Shift Eviction, 2-Crash Subprocess Recovery & Strategy E Fault 1/3

- **`P1-A` Cold-Start & Mid-Crash Eviction Recovery (`W1 E`, `n=2` live):** Epoch 1 started cold, cold-loaded `qwen2.5:1.5b` (`SMALL`) on `extract_thresholds`, committed `calculate_amount`, and died via `os._exit(137)`. Pre-resume `/api/ps` re-observation detected `['small']` (`14.346`, `73.897 ms`; SQLite load `6.934`, `6.871 ms`). On `--resume`, `draft_letter` selected `LARGE` under `P1-A`, triggering real **`SMALL` eviction (`1` per run: `86.987 ms` & `80.002 ms`)**, `ResourceGuard` (`159.390 ms` & `182.686 ms`), and `LARGE` cold load (`4` total cold loads across `2` runs), completing **`2/2` `ANSWER` (`55.00`)** with **`0` repeated steps** in `11133.277 ± 53.597 ms` in-proc / `12447.606 ± 172.074 ms` two-subproc.
- **Repeated `2`-Crash Recovery Across `3` Live Subprocesses (`W1 E P1-B`, `n=1` live):** Crashed after `retrieve_policy`, resumed & crashed again after `calculate_amount`, resumed a 3rd time to **`ANSWER` (`55.00`)** in `10132.138 ms` in-proc / `11806.414 ms` 3-subproc with `2` LLM calls (`1163/192` tokens), `2` cold loads, and `0` repeated steps (offline counterpart: `50.653 ms` in-proc / `1452.672 ms` 3-subproc).
- **Fault 1 under Adaptive Strategy `E` (`malformed_json`, `n=2` live):** `2/2` escalated cleanly (`SMALL -> LARGE` on `extract_thresholds`, `total_escalations=1` per run, `3` LLM calls/run) to **`ANSWER` (`55.00`)** in `4727.060 ± 78.597 ms` in-proc / `5524.776 ± 183.755 ms` subproc.
- **Fault 3 under Strategy `E` (`MODEL_UNAVAILABLE`, `TIMEOUT`, `n=1` each live):** `2/2` halted deterministically as `FAILED` (`65.710 ms`, `23.453 ms` in-proc; `791.897 ms`, `788.230 ms` subproc) with `0` escalations and preserved `retrieve_policy = SUCCEEDED`.

### 3.3 Aggregate Proportion Uncertainty Across All `106` Preserved Stage 5B Trials (`134245Z + 134620Z + 141606Z`)

- **Fault 2 checkpoint-resume recovery:** **`26/26`** overall (`rate = 1.0000`, exact Wilson 95% CI **`[0.8713, 1.0000]`**); live-only subset **`13/13`** (Wilson 95% CI **`[0.7719, 1.0000]`**).
- **Duplicate committed steps across non-restart trials:** **`0/86`** (`rate = 0.0000`, Wilson 95% CI **`[0.0000, 0.0428]`**).
- **Fault 1 terminal `ANSWER` (`55.00`):** **`8/8`** (`1.0000`, Wilson 95% CI **`[0.6756, 1.0000]`**); strict `134245Z` runner assertion flag **`7/8`** (`0.8750`, Wilson **`[0.5291, 0.9776]`**).
- **Fault 3 deterministic `FAILED` with `0` escalations:** **`12/12`** (`1.0000`, Wilson 95% CI **`[0.7575, 1.0000]`**).

---

## 4. Remaining Unmet Acceptance Requirements & Stage 6+ Boundaries

1. **Stage 5B Acceptance Status:** Functional reliability gates (`A7`: 3 fault scenarios in CI + locally with `0` duplicate committed steps, concurrent OS lock rejection, Strategy `F` tier preservation, independent ground-truth correctness, load/eviction & init overhead breakdown, negative `ResourceGuard`/mock boundary preservation) are satisfied for dev validation; small-sample cells (`n=1..3`) yield wide exploratory CIs and **must not be overclaimed as statistically powered confirmatory proofs**. Power-loss survivability relies on WAL `PRAGMA synchronous=FULL` + OS/hardware write barriers (not hardware power-cut tested).
2. **Deferred Project Criteria (Not Stage 5B / Not Started):** Held-out dataset construction (`120` tasks, `48 dev / 72 held-out` by family), `docs/PREREGISTRATION.md`, `bench-v1` tag, confirmatory paired bootstrap runs (`A1–A6`, `10,000` resamples), Fernet checkpoint encryption (`D10`), `H4` logistic regression router ablation, `REPRODUCE.md`/`CASEBOOK.md`/`LIMITATIONS.md`, and static HTTPS trace-replay deployment (`A8–A10`).