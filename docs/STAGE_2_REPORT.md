# Switchboard v3 — Stage 2 Completion Report (`STAGE_2_REPORT.md`)

**Date:** 2026-12-06 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)  
**Git HEAD:** `854b174` (Stage 2D). Stage 2E and Stage 2F remain uncommitted for review (the separate Stage 2E `git add` command was denied by user permission control).  
**Stage 2 Status:** **Stage 2 COMPLETE (2A → 2B → 2C → 2D → 2E → 2F).** Adaptive routing (`Strategies C–F`), SQLite checkpointing/resume, and the final frozen benchmark dataset have not begun.

---

## 1. Stage 2 Milestone & Commit History

| Stage | Commit / Status | Summary |
|---|---|---|
| **Stage 2A** | `38fe811` | Typed bounded `W1`/`W2` DAG contracts (`planner/contracts.py`, `templates.py`), `SequentialWorkflowRuntime` (`runtime/state_machine.py`), `ANSWER`/`ABSTAIN`/`REFUSE`/`FAILED` outcomes, audit fixes, `ADR-0009` |
| **Stage 2B** | `db2111c` | Deterministic read-only BM25 retriever (`executors/retrieval.py`), `dev_synthetic` corpus (`executors/dev_corpus.py`), content hashes, prompt-injection isolation, audit fixes, `ADR-0010` |
| **Stage 2C** | `912a850` | Strict bounded JSON parser (`validators/json_parser.py`), `ContextPacker` (`num_ctx=2048`, `256` gen + `64` template reserves), `SwitchboardStepValidator`, audit fixes, `ADR-0011` |
| **Stage 2D** | `854b174` | Complete W1 pipeline (`runtime/w1_workflow.py`), `derive_trusted_w1_calculation`, live W1 smoke validation (`stage2d_*_20261206T080946Z.*`), audit fixes, `ADR-0012` |
| **Stage 2E** | *Uncommitted atop `854b174`* | Complete W2 Q&A + summary pipeline (`runtime/w2_workflow.py`), `collect_step_telemetry`, shared-citation check, live W2 smoke validation (`stage2e_*_20261206T083015Z.*`), `ADR-0013` |
| **Stage 2F** | *Uncommitted atop `854b174`* | Unified `SwitchboardWorkflowRunner` / `execute_workflow` (`runtime/pipeline.py`), minimal CLI (`cli.py`, `__main__.py`), `response_format="json"` live evaluation (`stage2f_*_20261206T091713Z.*`), `ADR-0014`, `STAGE_2_REPORT.md` |

---

## 2. Stage 2 Architecture Implemented

- **Workflow Contracts & Sequential State Machine ([contracts.py](file:///C:/switchboard/src/switchboard/planner/contracts.py), [templates.py](file:///C:/switchboard/src/switchboard/planner/templates.py), [state_machine.py](file:///C:/switchboard/src/switchboard/runtime/state_machine.py)):**
  - Predefined acyclic DAG templates: **W1** (`retrieve_policy -> extract_thresholds -> calculate_amount -> draft_letter -> validate_letter`, 5 steps) and **W2** (`retrieve_passages -> answer_with_citations -> structured_summary -> validate_summary`, 4 steps).
  - Legal lifecycle transitions (`PENDING -> RUNNING -> SUCCEEDED | FAILED | ABSTAINED | REFUSED`), bounded step/attempt budgets, fixed `ModelTier` execution (zero hidden retries or escalation), and strict separation between `ExecutionErrorKind` infrastructure failures (`TIMEOUT`, `MODEL_UNAVAILABLE`, `RESOURCE_GUARD_ABORT`) and task outcomes (`ANSWER`, `ABSTAIN`, `REFUSE`, `FAILED`).
- **Deterministic Read-Only BM25 Retrieval ([retrieval.py](file:///C:/switchboard/src/switchboard/executors/retrieval.py), [dev_corpus.py](file:///C:/switchboard/src/switchboard/executors/dev_corpus.py)):**
  - Pure-Python Okapi BM25 ranking with deterministic tokenization, rank-order tie-breaking, canonical document/passage SHA-256 hashes, untrusted-data tagging, and explicit `EMPTY_QUERY` / `NO_EVIDENCE` abstention triggers on `switchboard_dev_v1` (`dev_synthetic`).
- **Validators, Context Packer & Strict JSON ([json_parser.py](file:///C:/switchboard/src/switchboard/validators/json_parser.py), [context_packer.py](file:///C:/switchboard/src/switchboard/validators/context_packer.py), [workflow_validators.py](file:///C:/switchboard/src/switchboard/validators/workflow_validators.py)):**
  - `parse_strict_json_object` rejects duplicate keys, `NaN`/`Infinity`, oversized inputs (`> 16,384` bytes), nesting `> 8`, and trailing or Markdown-fenced prose.
  - `ContextPacker` enforces `num_ctx=2048` (`256` generation tokens + `64` template overhead = `1728` prompt budget), escapes delimiter injections, and scopes valid citations strictly to evidence hits actually packed into the prompt.
  - `SwitchboardStepValidator` distinguishes schema validity, citation validity, numerical consistency, `heuristic_lexical_overlap`, and `entailment_proven=False`, while `derive_trusted_w1_calculation` derives calculator operations exclusively from trusted `doc_family` rules.
- **Unified Runner & CLI ([pipeline.py](file:///C:/switchboard/src/switchboard/runtime/pipeline.py), [_telemetry.py](file:///C:/switchboard/src/switchboard/runtime/_telemetry.py), [cli.py](file:///C:/switchboard/src/switchboard/cli.py)):**
  - `SwitchboardWorkflowRunner`, `execute_workflow`, and `summarize_workflow_run` consolidate W1/W2 execution over `WORKFLOW_PROFILES` without duplicated orchestration logic.
  - Minimal CLI (`python -m switchboard run --workflow W1|W2 ...`) exposes `--tier`, `--regime P1-A|P1-B`, `--format json|none`, `--mock`, `--deny-policy`, `--max-steps`, `--max-attempts`, and `--output-json`.

---

## 3. Live Evaluation: Pre-JSON Baseline vs. Uniform `response_format="json"`

All historical attempts are preserved in separate unique JSONL/summary files under `bench/results/` without alteration or silent output repair.

### A. Pre-JSON Baseline (`response_format=None`)
- **Stage 2D W1 Live ([stage2d_w1_summary_20261206T080946Z.json](file:///C:/switchboard/bench/results/stage2d_w1_summary_20261206T080946Z.json)):**
  - `SMALL` (`qwen2.5:1.5b-instruct-q4_K_M`): `0/2` policy tasks answered (`3652.699 ms` / `102` eval tokens; `756.372 ms` / `93` eval tokens) — both failed at `extract_thresholds` with `[schema_error] MALFORMED_JSON_OBJECT` due to ```` ```json ```` Markdown fences; `1/1` unindexed query returned `ABSTAIN` (`0.108 ms`, `0` LLM tokens).
  - `LARGE` (`qwen2.5:7b-instruct-q4_K_M`): `2/2` `ANSWER` (`8473.86 ms` cold load, `1653` prompt / `151` eval tokens; `4251.612 ms` warm reuse, `1661` prompt / `171` eval tokens).
- **Stage 2E W2 Live ([stage2e_w2_summary_20261206T083015Z.json](file:///C:/switchboard/bench/results/stage2e_w2_summary_20261206T083015Z.json)):**
  - `SMALL`: `0/2` Q&A tasks answered (`3281.328 ms` / `88` eval tokens; `680.986 ms` / `84` eval tokens) — both failed at `answer_with_citations` with `[schema_error] MALFORMED_JSON_OBJECT` (Markdown fences); `1/1` unindexed query returned `ABSTAIN` (`0.095 ms`, `0` LLM tokens).
  - `LARGE`: `2/2` `ANSWER` (`7754.657 ms` cold load + `1.5B` eviction, `1002` prompt / `126` eval tokens; `3097.109 ms` warm reuse, `995` prompt / `128` eval tokens).

### B. Stage 2F Matched Evaluation (`response_format="json"`, 12 runs)
Raw artifacts: [stage2f_structured_json_live_20261206T091713Z.jsonl](file:///C:/switchboard/bench/results/stage2f_structured_json_live_20261206T091713Z.jsonl), [stage2f_structured_json_summary_20261206T091713Z.json](file:///C:/switchboard/bench/results/stage2f_structured_json_summary_20261206T091713Z.json).  
Preflight environment: `avail_bytes=4,049,600,512` (`76%` RAM load), `free_mib=7804` / `8188 MiB` VRAM, clean residency.

| Tier | Task | Outcome | Wall (ms) | Prompt / Eval Tokens | Notes |
|---|---|---|---|---|---|
| `SMALL` | `w1_attendance` | `FAILED` | `4897.351` | `1172` / `284` | Passed `extract_thresholds` + deterministic `calculate_amount` (`55.00`); failed `draft_letter` (`[arithmetic_mismatch]`: model claimed `100.00`) |
| `SMALL` | `w1_tuition_refund` | `FAILED` | `2107.792` | `1193` / `281` | Passed `extract_thresholds` + `calculate_amount` (`1750.00`); failed `draft_letter` (`MALFORMED_JSON_OBJECT` after hitting `num_predict=192` token limit mid-letter) |
| `SMALL` | `w1_attendance_cap` | `ANSWER` | `1926.042` | `1173` / `257` | All 5 steps succeeded (`100.00 == 100.00`) |
| `SMALL` | `w2_library` | `FAILED` | `766.525` | `471` / `89` | Strict type error on `claimed_numbers` (`'6 general circulation volumes'`) |
| `SMALL` | `w2_compute_lab` | `FAILED` | `745.470` | `471` / `83` | Strict type error on `claimed_numbers` (`'4 hour blocks'`) |
| `SMALL` | `w2_abstain` | `ABSTAIN` | `0.144` | `0` / `0` | Clean post-retrieval abstention |
| `LARGE` | `w1_attendance` | `ANSWER` | `8516.865` | `1159` / `155` | Cold load + `1.5B` eviction; `55.00 == 55.00` |
| `LARGE` | `w1_tuition_refund` | `ANSWER` | `3585.376` | `1182` / `145` | Warm reuse; `1750.00 == 1750.00` |
| `LARGE` | `w1_attendance_cap` | `ANSWER` | `4236.400` | `1160` / `181` | Warm reuse; `100.00 == 100.00` |
| `LARGE` | `w2_library` | `ANSWER` | `3163.461` | `1002` / `126` | All 4 steps verified; `entailment_proven=False` |
| `LARGE` | `w2_compute_lab` | `ANSWER` | `3091.872` | `995` / `128` | All 4 steps verified; `entailment_proven=False` |
| `LARGE` | `w1_abstain` | `ABSTAIN` | `0.101` | `0` / `0` | Clean post-retrieval abstention |

**Decision ([ADR-0014](file:///C:/switchboard/docs/adr/0014-unified-stage2-runner-and-json-format.md)):** Adopt `response_format="json"` uniformly as the default for W1, W2, the CLI, and future routing strategies `A–F`. It eliminated `100%` of superficial Markdown fence failures while keeping strict validators intact, preserving genuine model reasoning/type failure signals (`SMALL` achieved `1/5` task `ANSWER` vs `LARGE` `5/5`). Opt-in live integration tests (`tests/integration/test_w1_live_smoke.py` + `tests/integration/test_w2_live_smoke.py`) passed `2/2` in `24.21s` under `--run-live` with default `response_format="json"`.

---

## 4. Stage 2 Acceptance Checklist & Limitations

- [x] **2A:** Bounded W1/W2 workflow contracts and deterministic sequential runtime (`38fe811`, `ADR-0009`).
- [x] **2B:** Deterministic read-only BM25 retrieval + synthetic dev corpus with provenance hashes (`db2111c`, `ADR-0010`).
- [x] **2C:** Strict JSON parser, `ContextPacker` (`num_ctx=2048`), and typed citation/arithmetic validators (`912a850`, `ADR-0011`).
- [x] **2D:** End-to-end W1 workflow, trusted calculation rule derivation, and live validation (`854b174`, `ADR-0012`).
- [x] **2E:** End-to-end W2 workflow, shared telemetry collector, shared-citation check, and live validation (uncommitted atop `854b174`, `ADR-0013`).
- [x] **2F:** Unified `SwitchboardWorkflowRunner`, minimal W1/W2 CLI, matched `response_format="json"` live evaluation, and `STAGE_2_REPORT.md` (uncommitted atop `854b174`, `ADR-0014`).
- [x] All `137` offline unit/contract tests pass (`3` opt-in `--run-live` integration tests skipped cleanly in offline mode).
- **Limitations & Out-of-Scope Notes:**
  - `Switchboard_v3_Build_Spec.pdf` hash and historical Stage 0 / Stage 1 / Stage 2D artifacts remain unchanged; Stage 2E and 2F remain uncommitted for review because `git add` was denied by user permission controls.
  - Lexical validation (`heuristic_lexical_overlap`) does not establish full semantic entailment (`entailment_proven=False`).
  - `SMALL` (`1.5B`) exhibits residual downstream errors (`w1_attendance` arithmetic contradiction, `w1_tuition_refund` `num_predict=192` JSON truncation, `w2_*` prose inside `claimed_numbers`), motivating Stage 3 selective escalation/verification studies (`Strategies C–F`).
  - Adaptive routing (`Strategies C–F`), SQLite checkpointing/resume, final benchmark dataset creation/freezing, and hosted CI verification remain deferred to Stage 3+.
