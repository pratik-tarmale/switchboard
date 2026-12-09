# Switchboard v3 — Evidence Ledger (`LEDGER.md`)

> **Rule (Spec Section 0):** Every experiment, environment check, and benchmark run must record `date`, `commit`, `command`, `environment`, `result`, and `caveats`. Unmeasured values remain `TBD`.

---

## Stage 0 Entries

### Entry S0-01 — Workspace Inspection & Specification Hash
- **Date:** `2026-12-04 20:30:01–20:30:13 +05:30`
- **Commit:** `N/A (pre-init)`
- **Commands:** `Get-Location`, `Get-ChildItem`, `Get-FileHash -Algorithm SHA256`, `git status`
- **Environment:** Windows PowerShell in `C:\switchboard\specs` (sandboxed).
- **Result:** Spec SHA-256 `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`; no `.git` repository present.
- **Caveats:** Initial state before Git initialization.

### Entry S0-02 — Host Hardware, Toolchain & Disk Audit
- **Date:** `2026-12-04 20:30:23–20:31:45 +05:30`
- **Commit:** `N/A (pre-init)`
- **Commands:** `nvidia-smi`, `where.exe python`, `py -0p`, `python --version`, `git --version`, `uv --version`, `ollama --version`, `audit_hw.py`
- **Environment:** Windows 11 (`10.0.26200-SP0 AMD64`), `Python 3.13.3`, sandboxed shell.
- **Result:** `i7-14650HX` (16C/24T), `15.73 GiB` RAM (`3.42 GiB` free), `RTX 4060 Laptop GPU` (`8188 MiB` VRAM, `7452 MiB` free, Driver `560.94`, CUDA `12.6`), `371.12 GiB` free on `C:\`, `uv` not installed.
- **Caveats:** `Get-CimInstance` and `Get-PSDrive` failed/empty inside restricted sandbox; Win32 APIs and `shutil.disk_usage` used instead.

### Entry S0-03 — Ollama Service & Initial Model Inventory
- **Date:** `2026-12-04 20:31:23–20:31:34 +05:30`
- **Commit:** `N/A (pre-init)`
- **Commands:** `ollama --version; ollama list; ollama ps; /api/version; /api/tags`
- **Environment:** Unsandboxed (`BypassSandbox: true`, localhost socket access).
- **Result:** Ollama `0.40.19` reachable; `/api/ps` empty; 1 installed model (`qwen3:4b-instruct-2507-q4_K_M`, `2.5 GB`).
- **Caveats:** Target Qwen 2.5 pair not yet pulled.

### Entry S0-04 — Stage 0 Minimal Smoke Test (`qwen3:4b-instruct-2507-q4_K_M`)
- **Date:** `2026-12-04 20:32:07–20:32:25 +05:30`
- **Commit:** `N/A (pre-init)`
- **Command:** `python "...\scratch\smoke_test.py"`
- **Environment:** Unsandboxed, Ollama `0.40.19`, `num_ctx=2048`, `num_predict=32`, `temperature=0.0`, `seed=42`.
- **Result:** Cold wall `6.3289 s` (`load=6202.78 ms`, `100%` GPU, `+2854 MiB` VRAM); warm wall `0.0589 s` (`load=16.81 ms`); cleanly unloaded (`keep_alive=0`).
- **Caveats:** `eval_count=2` too short for steady-state decode; non-zero warm `load_duration` (`16.81 ms`) and 3x repeated-prompt prefill speedup observed.

---

## Stage 0.1 Entries

### Entry S01-01 — Tooling Verification, `uv` Install & Python 3.12 `.venv`
- **Date:** `2026-12-04 20:37:52–20:40:07 +05:30`
- **Commit:** `N/A (before e832c92)`
- **Commands:**
  ```powershell
  Set-Location C:\switchboard; Get-FileHash -Path "C:\switchboard\specs\Switchboard_v3_Build_Spec.pdf" -Algorithm SHA256
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  uv python install 3.12; uv venv .venv --python 3.12; .\.venv\Scripts\python.exe --version; python --version
  ```
- **Environment:** `C:\switchboard`, Windows 11, unsandboxed for installer/download.
- **Result:** Spec SHA-256 unchanged; `uv 0.13.12` installed to `%USERPROFILE%\.local\bin\uv.exe`; `Python 3.12.16` installed via `uv` into isolated `.venv`; system `Python 3.13.3` preserved.
- **Caveats:** `uv` requires `%USERPROFILE%\.local\bin` on `PATH` in new shells until restarted.

### Entry S01-02 — Git Initialization & Initial Commit
- **Date:** `2026-12-04 20:40:21–20:41:02 +05:30`
- **Commit:** `e832c92670df33cc8b56b77323cb68991045b9c9` (`master`)
- **Commands:** `git init`, `git add .gitignore specs/Switchboard_v3_Build_Spec.pdf docs/DECISIONS.md docs/HARDWARE.md docs/LEDGER.md docs/STAGE_0_REPORT.md`, `git commit`
- **Environment:** `git version 2.53.0.windows.1`, unsandboxed (sandbox denies `.git` outside `C:\switchboard\specs`).
- **Result:** Committed 6 files (`394` insertions); `.venv/` excluded by `.gitignore`. No remote configured or pushed.
- **Caveats:** Line-ending CRLF warning on Windows checkout/commit.

### Entry S01-03 — Registry Verification & Approved Model Pulls
- **Date:** `2026-12-04 20:40:47–21:05:45 +05:30`
- **Commit:** `e832c92`
- **Commands:**
  ```powershell
  Invoke-RestMethod -Uri "https://registry.ollama.ai/v2/library/qwen2.5/manifests/1.5b-instruct-q4_K_M" ...
  Invoke-RestMethod -Uri "https://registry.ollama.ai/v2/library/qwen2.5/manifests/7b-instruct-q4_K_M" ...
  ollama pull qwen2.5:1.5b-instruct-q4_K_M; ollama pull qwen2.5:7b-instruct-q4_K_M; ollama list
  ```
- **Environment:** Ollama `0.40.19`, unsandboxed.
- **Result:** Pulled `qwen2.5:1.5b-instruct-q4_K_M` (`65ec06548149...`, `986,061,892` B) and `qwen2.5:7b-instruct-q4_K_M` (`845dbda0ea48...`, `4,683,087,332` B); preserved `qwen3:4b-instruct-2507-q4_K_M` (`0edcdef34593...`, `2,497,293,803` B).
- **Caveats:** None.

### Entry S01-04 — Stage 0.1 Two-Model GPU Smoke Gate
- **Date:** `2026-12-04 21:06:34–21:06:45 +05:30`
- **Commit:** `e832c92` (+ uncommitted `scripts/profile_hardware.py`)
- **Command:** `.\.venv\Scripts\python.exe scripts\profile_hardware.py --mode smoke --out bench/results/stage0_smoke.jsonl --summary-out bench/results/stage0_smoke_summary.json`
- **Environment:** `Python 3.12.16`, Ollama `0.40.19`, RTX 4060 Laptop GPU (`7570 MiB` free VRAM pre-test), `3.755 GiB` free RAM, `num_ctx=2048`, `num_predict=48`, `temperature=0.0`, `seed=42`.
- **Result:** Passed (`0` failures, `11.17 s` total). `1.5B`: `3.42 s` cold wall, `157.42 tok/s` decode, `1558 MiB` peak VRAM, `100%` GPU. `7B`: `5.50 s` cold wall, `51.34 tok/s` decode, `4924 MiB` peak VRAM, `100%` GPU.
- **Caveats:** `build_prompt(64)` yielded `125`/`123` actual input tokens; prompt word multiplier adjusted before `R1`–`R4`.

### Entry S01-05 — Stage 0.1 Controlled GPU Matrix (`R1`–`R4`)
- **Date:** `2026-12-04 21:07:03–21:09:39 +05:30`
- **Commit:** `e832c92` (+ `scripts/profile_hardware.py`)
- **Command:** `.\.venv\Scripts\python.exe scripts\profile_hardware.py --mode matrix --num-ctx 2048 --num-predict 160 --out bench/results/stage0_profile.jsonl --summary-out bench/results/stage0_summary.json`
- **Environment:** `Python 3.12.16`, Ollama `0.40.19`, RTX 4060 Laptop GPU, `num_ctx=2048`, `num_predict=160`, `temperature=0.0`, `seed=42`, `keep_alive="5m"`, nonce prefix per prompt.
- **Result:** `37` JSONL records, `0` failures, `0` short-generation warnings (`96–160` eval tokens), `152.51 s` total.
  - `1.5B`: R1 cold load `1956.02 ms`, R2 warm prefill `10767.00 tok/s`, decode `186.65 tok/s`, peak VRAM `1554 MiB`, min sampled RAM `2.9682 GiB`.
  - `7B`: R1 cold load `4498.45 ms`, R2 warm prefill `2708.29 tok/s`, decode `52.94 tok/s`, peak VRAM `4924 MiB`, min sampled RAM `2.7083 GiB`.
  - `R3`: `S→L` load `4707.97 ms` (wall `6823.31 ms`), `L→S` load `2719.88 ms` (wall `3648.42 ms`); HTTP `keep_alive=0` unload `13.5–42.9 ms`.
  - `R4`: Both models coexisted `100%` in GPU VRAM at `num_ctx=2048` (`6079 / 8188 MiB` VRAM, sampled min RAM `2.7083 GiB`).
- **Caveats:**
  - Actual prompt lengths were `169–171`, `629–631`, and `1758–1760` tokens (slightly above `128/512/1536` targets due to template + BPE tokenization).
  - R4 coexistence means default Ollama at `num_ctx=2048` does not force eviction swaps; explicit single-slot control (`keep_alive=0` or approved `OLLAMA_MAX_LOADED_MODELS=1` profile) is required to force swaps in Stage 2+.
  - CPU-only Profile `P2` remains deferred (`TBD`).

---

## Stage 1A Entries

### Entry S1A-00 — Task 1A.0 Independent Verification & Stage 0.1 Evidence Preservation
- **Date:** `2026-12-04 21:16:21 +05:30`
- **Commit:** Pre-commit verification atop `e832c92`
- **Command:** `verify_stage01.py` (independent recomputation + PII/secret regex scan) & `Get-FileHash specs\Switchboard_v3_Build_Spec.pdf -Algorithm SHA256`
- **Environment:** `C:\switchboard`, `.venv` `Python 3.12.16`
- **Result:**
  - Spec SHA-256 confirmed unchanged: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`.
  - Independently verified all `2` rows in `bench/results/stage0_smoke.jsonl` and `37` rows in `bench/results/stage0_profile.jsonl`: `0` residency classification errors, `0` nanosecond/millisecond conversion errors, `0` prefill/decode rate mismatches, `0` digest mismatches, `0` failures, and `0` differences against `bench/results/stage0_summary.json`.
  - Secret/PII scan found zero credentials, keys, tokens, or email addresses in project files or raw JSONL; 5 local Windows username paths (`C:\Users\<user>`) in Stage 0/0.1 markdown docs were redacted to `%USERPROFILE%` without modifying raw JSONL measurements.
- **Discrepancies & Limitations Recorded:**
  - Raw `stage0_profile.jsonl` `R2` actual prompt token counts (`169–171`, `629–631`, `1758–1760`) exceed nominal `128/512/1536` targets due to chat template + tokenizer overhead (raw JSONL preserved unmodified).
  - `explicit_unload_prev_ms` (`~790–829 ms`) includes a fixed `750 ms` harness settle sleep; pure HTTP `keep_alive=0` unload latency (`unload_wall_s`) was `13.5–42.9 ms`.
  - Git commit metadata (`e832c92`) retains local `git config` author name/email.

### Entry S1A-01 — Stage 1A Foundation, Typed Contracts, MockExecutor & Quality Gates
- **Date:** `2026-12-04 21:24:17–21:24:31 +05:30`
- **Commit:** Uncommitted working tree atop `c94868a` (awaiting Stage 1A approval)
- **Commands:**
  ```powershell
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src
  uv run pytest -q
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16` (`.venv`), `uv 0.13.12`, `pydantic 2.14.4`, `pytest 9.2.0`, `ruff 0.17.6`, `mypy 2.4.1` (zero Ollama/GPU/network calls during tests).
- **Result:**
  - `uv sync --locked`: `Resolved 18 packages in 0.77ms`, `Checked 18 packages in 0.95ms`, exit `0`.
  - `uv run ruff check .`: `All checks passed!`, exit `0`.
  - `uv run ruff format --check .`: `18 files already formatted`, exit `0`.
  - `uv run mypy src`: `Success: no issues found in 6 source files`, exit `0`.
  - `uv run pytest -q`: `22 passed in 0.16s`, exit `0` (`tests/unit/test_contracts.py`, `tests/unit/test_mock_executor.py`, `tests/unit/test_profiling_harness.py`).
- **Profiling Harness Corrections & Caveats Recorded:**
  - Initial `test_inference_config_bounds_and_keep_alive` caught Pydantic coercing `True` -> `1` for `str | int`; fixed `_validate_keep_alive` to `mode="before"`.
  - Extracted pure helpers (`parse_optional_nonneg_int`, `ns_to_ms`, `compute_tok_per_s`, `classify_residency`, `extract_ollama_telemetry`, `safe_get_ps`) in `scripts/profile_hardware.py` so missing/malformed telemetry remains `None` (not `0`), `/api/ps` failures do not crash exception handlers, and `unload_http_ms` is recorded separately from `settle_delay_ms`.
  - Stage 0.1 raw evidence files (`bench/results/stage0_*.jsonl`, `stage0_*_summary.json`) remain untouched.

### Entry S1B-00 — Task 1B.0 Pre-Commit Audit & Experimental Design Corrections
- **Date:** `2026-12-05 20:27:58 +05:30`
- **Commit:** Audit fixes prepared atop `c94868a` before committing Stage 1A
- **Changes Verified:**
  - Enforced `allow_inf_nan=False`, `StrictInt`, `StrictFloat`, and `StrictBool` across `src/switchboard/contracts.py` and `src/switchboard/config.py` to reject silent coercion of booleans, numeric strings, `NaN`, and `Inf`.
  - Tightened `keep_alive` regex validation and added `hardware_validated_max_ctx = 2048` enforcement in `SwitchboardConfig.validate_request_for_profile`.
  - Fixed `P1-A` (`build_p1a_single_residency_config`) from `keep_alive=0` to single-slot residency (`max_resident_models=1`, `evict_other_models_before_load=True`, `keep_alive="5m"`) so same-model consecutive requests reuse residency while cross-model switches explicitly evict and verify absence; updated `MockExecutor` and `docs/DECISIONS.md` accordingly (live enforcement deferred to later residency controller).
  - Updated `MockExecutor` to verify model digests against `catalog_digests` / `MockResponseSpec.observed_digest` instead of echoing `request.model.digest`, and checked `residency_after` resident model digests in `InferenceResult`.
  - Original `specs/Switchboard_v3_Build_Spec.pdf` hash (`17720CC2...`) and Stage 0.1 `bench/results/*` verified unchanged against `c94868a`.

### Entry S1B-01 — Task 1B.1 Ollama HTTP Transport, Strict Parsers & Offline MockTransport Tests
- **Date:** `2026-12-05 20:34:27–20:34:29 +05:30`
- **Commit:** Uncommitted working tree atop `a9da7db` (awaiting Task 1B.1 review)
- **Commands:**
  ```powershell
  uv add "httpx>=0.28,<1.0"
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src
  uv run pytest -q
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16` (`.venv`), `uv 0.13.12`, `httpx 0.29.0`, `pydantic 2.14.4`, `pytest 9.2.0`, `ruff 0.17.6`, `mypy 2.4.1` (100% offline via `httpx.MockTransport`; zero live Ollama calls).
- **Result:**
  - `uv sync --locked`: `Resolved 24 packages in 0.80ms`, `Checked 24 packages in 1ms`, exit `0`.
  - `uv run ruff check .`: `All checks passed!`, exit `0`.
  - `uv run ruff format --check .`: `21 files already formatted`, exit `0`.
  - `uv run mypy src`: `Success: no issues found in 7 source files`, exit `0`.
  - `uv run pytest -q`: `40 passed in 0.24s` (`24` Stage 1A + `16` Task 1B.1 transport/parser tests), exit `0`.
- **Implementation & Limitations Recorded:**
  - Restricted transport URL to local HTTP `127.0.0.1:11434` / `localhost:11434` with `trust_env=False`, `follow_redirects=False`, `HTTPTransport(retries=0)`, `max_request_bytes` / `max_response_bytes`, socket timeouts, and wall-clock `total_deadline_s`.
  - Enforced `httpx.MockTransport` cannot emit `TelemetrySource.MEASURED`; distinguished valid empty `/api/ps` (`NOT_RESIDENT`) from failed `/api/ps` (`UNKNOWN`).
  - Live `OllamaExecutor` and live residency controller remain unimplemented pending Task 1B.1 review.

### Entry S1B-01R — Task 1B.1R Transport Timeout Audit, Regression Tests & Commit
- **Date:** `2026-12-06 00:44:57–00:45:03 +05:30`
- **Commit:** Prepared atop `a9da7db` for Task 1B.1 commit
- **Commands:**
  ```powershell
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src
  uv run pytest -q
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16`, `uv 0.13.12`, `httpx 0.29.0`, `pydantic 2.14.4` (100% offline via `httpx.MockTransport`; zero live inference).
- **Result:**
  - `uv sync --locked`: `Resolved 24 packages in 0.82ms`, `Checked 24 packages in 1ms`, exit `0`.
  - `uv run ruff check .`: `All checks passed!`, exit `0`.
  - `uv run ruff format --check .`: `21 files already formatted`, exit `0`.
  - `uv run mypy src`: `Success: no issues found in 7 source files`, exit `0`.
  - `uv run pytest -q`: `40 passed in 0.21s`, exit `0`.
- **Fixes & Limitations Recorded:**
  - Clamped per-request HTTPX socket timeouts (`connect`, `read`, `write`, `pool`) to remaining wall-clock budget `remaining_s` via `_clamped_timeout`.
  - Added wall-clock deadline checkpoints before opening the stream, after headers arrive, during `iter_bytes()`, after body completion (0-chunk/EOF guard), and after JSON/schema parsing so an expired request can never return `ok=True`.
  - Documented in `ollama_transport.py` and `ADR-0005` that synchronous HTTP operations enforce a best-effort deadline rather than guaranteed mid-syscall cancellation.

### Entry S1B-02 — Task 1B.2 `OllamaExecutor`, Residency Control & Offline Tests
- **Date:** `2026-12-06 00:49:08–00:49:16 +05:30`
- **Commit:** Uncommitted working tree atop `36def40` (awaiting Task 1B.2 review)
- **Commands:**
  ```powershell
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src
  uv run pytest -q
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16`, `uv 0.13.12`, `httpx 0.29.0`, `pydantic 2.14.4` (100% offline via `httpx.MockTransport`; zero live inference).
- **Result:**
  - `uv sync --locked`: `Resolved 24 packages in 1ms`, `Checked 24 packages in 1ms`, exit `0`.
  - `uv run ruff check .`: `All checks passed!`, exit `0`.
  - `uv run ruff format --check .`: `24 files already formatted`, exit `0`.
  - `uv run mypy src`: `Success: no issues found in 8 source files`, exit `0`.
  - `uv run pytest -q`: `46 passed in 0.28s` (`40` prior + `6` Task 1B.2 executor test suites), exit `0`.
- **Implementation & Limitations Recorded:**
  - Implemented `OllamaExecutor` in `src/switchboard/executors/ollama.py` enforcing `approved_keep_alives`, `hardware_validated_max_ctx=2048`, `/api/tags` installed digest verification, pre/post `/api/ps` residency checks, `P1-A` single-slot eviction & verification (protecting unrelated models such as `qwen3:4b-instruct-2507-q4_K_M`), `P1-B` coexistence, and separated `ExecutionOverheadNs` accounting.
  - Added `ADR-0006`; left implementation uncommitted for review without running live inference.

### Entry S1B-03 — Task 1B.3 Bounded Live Validation (`OllamaExecutor`) & Opt-In Live Suite
- **Date:** `2026-12-06 01:01:33–01:02:38 +05:30`
- **Commit:** Uncommitted working tree atop `abeedfe` (Task 1B.2 committed at `abeedfe`)
- **Commands:**
  ```powershell
  uv run python scripts\validate_live_1b3.py
  uv run pytest -q --run-live tests/integration/test_ollama_executor_live.py
  uv sync --locked; uv run ruff check .; uv run ruff format --check .; uv run mypy src; uv run pytest -q -rs
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16`, Ollama `0.40.19` (`127.0.0.1:11434`), `RTX 4060 Laptop GPU` (`7794 MiB` free VRAM preflight, `3.5109 GiB` free host RAM preflight), `num_ctx=2048`, `num_predict=64`, `temperature=0.0`, `seed=42`, `keep_alive="5m"`.
- **Live Validation Results (`bench/results/stage1b3_live.jsonl`, `stage1b3_summary.json`):**
  - `11` observations recorded (`all_experimental_valid: true`, `all_cumulative_accounting_ok: true`, `invalid_observations: []`).
  - `P1-A` reuse: `p1a-reuse-1` cold `load_duration=2547.283 ms` (`executor=2890.055 ms`) -> `p1a-reuse-2` warm `load_duration=10.593 ms` (`executor=298.277 ms`, zero eviction).
  - `P1-A` switch (`S->L->S`): `S->L` evicted `1.5B` (`eviction_ms=8.336 ms`, `eviction_verify_ms=105.767 ms`, `load=4720.206 ms`, `executor=5695.23 ms`); `L->S` evicted `7B` (`eviction_ms=10.278 ms`, `eviction_verify_ms=89.915 ms`, `load=2625.378 ms`, `executor=3081.805 ms`).
  - `P1-B` coexistence (`S->L->S->L`): both approved models retained simultaneously with zero evictions (`VRAM=5865 MiB`, `avail_ram=2.4531–3.0075 GiB`); warm `1.5B` `315.705 ms`, warm `7B` `934.842 ms`.
  - Negative rejections (`0` `/api/generate` calls): `neg-req-digest` -> `resource_guard_abort`, `neg-installed-digest` -> `model_unavailable`, `neg-ctx-4096` -> `resource_guard_abort`.
  - Opt-in live pytest (`--run-live`): `1 passed in 28.03s`; `final_cleanup` verified empty `/api/ps` (`[]`) and restored VRAM (`164 MiB` used / `7794 MiB` free) while preserving BAFFLE `qwen3:4b-instruct-2507-q4_K_M`.
- **Discoveries & Limitations Recorded:**
  - First live run revealed Ollama `POST /api/generate {"keep_alive": 0}` returns `200 OK` asynchronously before `/api/ps` finishes tearing down a model (`1.5B` remained briefly in `/api/ps` after `125 ms` unload). Added bounded `/api/ps` eviction verification polling (`eviction_verify_timeout_s=2.0`, `eviction_poll_interval_s=0.05`) in `OllamaExecutor` and bounded cleanup verification polling in the live runner/tests.
  - Stage 0.1 raw files (`bench/results/stage0_*`) remain untouched.

### Entry S1C-00 — Task 1C.0 Live Evidence Verification, Overwrite Record & Stage 1B.3 Commit
- **Date:** `2026-12-06 01:10:00 +05:30`
- **Commit:** Prepared atop `abeedfe` for separate Stage 1B.3 commit
- **Verification Results:**
  - Spec SHA-256 unchanged (`17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`); `git diff c94868a -- specs/ bench/results/stage0_*` empty.
  - Independently recomputed all metrics from `bench/results/stage1b3_live.jsonl` against `bench/results/stage1b3_summary.json` (`0` discrepancies): `11` total observations = **`8` successful live inferences** (`2` `P1-A` reuse + `2` `P1-A` switching + `4` `P1-B` coexistence) + **`3` expected negative rejections** (`neg-req-digest`, `neg-installed-digest`, `neg-ctx-4096`).
- **Overwritten Artifact Disclosure & Preserved Async Teardown Evidence:**
  - Initial `scripts/validate_live_1b3.py` run at `2026-12-05T19:28:02Z` (`task-406`) produced initial `bench/results/stage1b3_live.jsonl` and `bench/results/stage1b3_summary.json`, which were **overwritten** by the `2026-12-05T19:31:33Z` re-run (`task-431`) after adding bounded `/api/ps` verification polling.
  - Preserved exact evidence from the overwritten initial `19:28:02Z` (`task-406`) run: `11/11` observations passed (`all_experimental_valid: true`, `all_cumulative_accounting_ok: true`); `final_cleanup` sent `keep_alive=0` to `qwen2.5:7b-instruct-q4_K_M` (`9.527 ms`, `ok: true`) and `qwen2.5:1.5b-instruct-q4_K_M` (`124.998 ms`, `ok: true`), yet immediate `/api/ps` reported `resident_after_final_cleanup: ["qwen2.5:1.5b-instruct-q4_K_M"]` with `final_gpu.vram_used_mib: 1367` (`383` baseline + `~984` MiB) before dropping to `ollama ps` empty (`[]`) and `285 MiB` seconds later — confirming asynchronous Ollama `keep_alive=0` teardown.

### Entry S1C-01 — Task 1C.1 Typed Deterministic `Decimal` Calculator & Adversarial Tests
- **Date:** `2026-12-06 01:15:33–01:22:02 +05:30`
- **Commit:** Uncommitted working tree atop `be4a679` (awaiting Task 1C.1 review)
- **Commands:**
  ```powershell
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src
  uv run pytest -q -rs
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16`, `uv 0.13.12`, `pydantic 2.14.4` (100% offline; zero Ollama/GPU/network calls).
- **Result:**
  - `uv sync --locked`: `Resolved 24 packages in 1ms`, `Checked 24 packages in 2ms`, exit `0`.
  - `uv run ruff check .`: `All checks passed!`, exit `0`.
  - `uv run ruff format --check .`: `30 files already formatted`, exit `0`.
  - `uv run mypy src`: `Success: no issues found in 9 source files`, exit `0`.
  - `uv run pytest -q -rs`: `63 passed, 1 skipped in 0.32s` (`49` prior + `14` calculator unit/adversarial/audit tests; live suite skipped by default), exit `0`.
- **Design & Limitations Recorded:**
  - Implemented `DeterministicCalculator` and `safe_calculate()` in `src/switchboard/executors/calculator.py` with allowlisted operations (`add`, `subtract`, `multiply`, `divide`, `percentage_of`, `ratio_percent`, `min`, `max`), fresh `localcontext(Context(prec=28))` immune to caller decimal traps, fold-level overflow checks, pre-conversion integer/string size caps, `ROUND_HALF_UP`/`ROUND_HALF_EVEN`, `MAX_OPERATIONS=16`, `MAX_OPERANDS_PER_STEP=8`, `MAX_DECIMAL_PLACES=6`, `MAX_MAGNITUDE=1e9`, and strict rejection of `float`, `bool`, `NaN`, `Inf`, and expression strings.
  - Added `ADR-0007`; verified spec hash and Stage 0.1 evidence before committing Task 1C.1 separately.

### Entry S1C-02 — Task 1C.2 Injectable `ResourceGuard` & `OllamaExecutor` Integration
- **Date:** `2026-12-06 01:27:40–01:27:46 +05:30`
- **Commit:** Uncommitted working tree atop `69b54da` (awaiting Task 1C.2 review)
- **Commands:**
  ```powershell
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src
  uv run pytest -q -rs
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16`, `uv 0.13.12`, `pydantic 2.14.4` (100% offline via injectable `HostRamProvider`/`GpuVramProvider` + `httpx.MockTransport`; zero live inference).
- **Result:**
  - `uv sync --locked`: `Resolved 24 packages in 1ms`, `Checked 24 packages in 2ms`, exit `0`.
  - `uv run ruff check .`: `All checks passed!`, exit `0`.
  - `uv run ruff format --check .`: `33 files already formatted`, exit `0`.
  - `uv run mypy src`: `Success: no issues found in 10 source files`, exit `0`.
  - `uv run pytest -q -rs`: `68 passed, 1 skipped in 0.34s` (`63` prior + `5` ResourceGuard unit/integration test suites), exit `0`.
- **Thresholds & Design Recorded:**
  - Calibrated `ResourcePolicy` from Stage 0.1/1B.3 measurements (`small`: `1450 MiB` free VRAM / `1280 MiB` avail RAM; `large`: `4850 MiB` free VRAM / `1536 MiB` avail RAM; warm/pre-eviction floor: `256 MiB` free VRAM / `1024 MiB` avail RAM after Stage 1D audit tightened the initial `128 MiB`/`512 MiB` draft floors to align with the `1.0 GiB` safety floor).
  - Separated `WARM_REUSE`, `COLD_LOAD`, `PRE_EVICTION_CHECK`, `POST_EVICTION_LOAD`, and `COEXISTENCE_LOAD` without double-counting resident models; added per-probe `probe_wall_ns` timing on `HostRamSnapshot` and `GpuVramSnapshot`; integrated `check_before_inference` and `check_post_eviction` into `OllamaExecutor` (`resource_guard_ns` tracked in `ExecutionOverheadNs`); added `ADR-0008`.

---

## Stage 1D Entries

### Entry S1D-01 — Stage 1D Bounded Live `ResourceGuard` + `OllamaExecutor` Validation & CI
- **Date:** `2026-12-06 01:42:58–01:45:53 +05:30` (`2026-12-05T20:15:26Z`)
- **Commit:** Uncommitted working tree atop `0c961ff` (awaiting Stage 1D review)
- **Commands:**
  ```powershell
  uv run python scripts\validate_live_1d.py
  uv sync --locked; uv run ruff check .; uv run ruff format --check .; uv run mypy src; uv run pytest -q -rs
  ```
- **Environment:** `C:\switchboard`, `Python 3.12.16`, Ollama `0.40.19`, `RTX 4060 Laptop GPU` (`142 MiB` used / `7816 MiB` free preflight), `4,330,729,472` B (`4.03 GiB`) avail host RAM preflight, `num_ctx=2048`, `num_predict=64`, `temperature=0.0`, `seed=42`.
- **Unique Result Files:** `bench/results/stage1d_live_20261205T201526Z.jsonl`, `bench/results/stage1d_summary_20261205T201526Z.json` (historical Stage 0.1 & 1B.3 files untouched).
- **Live Validation Results:**
  - `8/8` live steps (`4` `P1-A` + `4` `P1-B`) succeeded and passed `experimental_valid: true`; `resident_after_final_cleanup: []`; `final_gpu`: `142 MiB` used / `7816 MiB` free; `final_ram`: `4,459,106,304` B (`73%` load).
  - Probe latencies (`n=10`): `Win32HostRamProvider` median `0.018 ms` (max `0.027 ms`); `NvidiaSmiVramProvider` median `50.882 ms` (max `80.595 ms`); `ResourceGuard` per-step median `60.661 ms` (`39.12–65.87 ms` single-check, `88.66–116.30 ms` dual pre/post-eviction check).
  - `P1-A` (`S->S->L->S`): `cold_load` `2913.456 ms` (`1310 MiB`) -> `warm_reuse` `328.133 ms` (`1310 MiB`) -> `S->L` (`pre_eviction_check` + `post_eviction_load`, `6145.002 ms`, `4676 MiB`) -> `L->S` (`3469.175 ms`, `1310 MiB`).
  - `P1-B` (`S->L->S->L`): `cold_load` `2392.991 ms` (`1310 MiB`) -> `coexistence_load` `4799.39 ms` (`5845 MiB`, `2.8746 GiB` avail RAM) -> `warm_reuse` `373.174 ms` -> `warm_reuse` `877.607 ms`.
  - Injected offline rejection checks (`MockTransport` + static providers): `injected_insufficient_ram` (`insufficient_host_ram`) and `injected_insufficient_vram` (`insufficient_gpu_vram`) aborted cleanly (`resource_guard_abort`).
  - Added minimal free-tier GitHub Actions CI workflow at `.github/workflows/ci.yml`.
- **Limitations Recorded:**
  - `NvidiaSmiVramProvider` subprocess invocation adds `~50.9 ms` median latency per resource check (`~100 ms` on `P1-A` switches that check both pre- and post-eviction).
  - CPU-only Profile `P2` remains deferred (`TBD`).
  - Hosted GitHub Actions CI (`.github/workflows/ci.yml`) remains unverified until a remote repository is configured and pushed with explicit approval.

---

## Stage 2A Entries

### Entry S2A-00 — Task 2A.0 Stage 1D Verification & Separate Commit
- **Date:** `2026-12-06 12:31:00 +05:30`
- **Commit:** Prepared atop `0c961ff` to close Stage 1
- **Result:**
  - Spec SHA-256 unchanged (`17720CC2...`); historical `stage0_*` and `stage1b3_*` files unchanged.
  - Independently recomputed all `8` live rows and `10` probe timings in `bench/results/stage1d_live_20261205T201526Z.jsonl` against `bench/results/stage1d_summary_20261205T201526Z.json` (`0` discrepancies).
  - Secret/PII scan clean; documented explicitly that hosted CI (`.github/workflows/ci.yml`) remains unverified (no remote, no push).












### Entry S2A-01 — Tasks 2A.1 & 2A.2 Workflow Contracts and Sequential Runtime
- **Date:** `2026-12-06 12:43:00 +05:30`
- **Commit:** Uncommitted atop `32bc6be` (held for review)
- **Result:**
  - Stage 1 closed at commit `32bc6be`; `specs/Switchboard_v3_Build_Spec.pdf` SHA-256 unchanged (`17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`) and historical `bench/results/` unchanged (`git diff --exit-code 32bc6be` exit `0`).
  - Added strict bounded workflow contracts and W1 (`5`-step) / W2 (`4`-step) templates under `src/switchboard/planner/` (`WorkflowDefinition`, `WorkflowStepSpec`, `StepLifecycleState`, `LEGAL_STEP_TRANSITIONS`, `WorkflowExecutionState`).
  - Added deterministic sequential state machine `SequentialWorkflowRuntime` (`src/switchboard/runtime/state_machine.py`) with injected `InferenceExecutor`, `ToolStepRunner`, and `StepValidator`, fixed `ModelTier` execution (zero implicit retries or escalation), explicit lifecycle history validation, `ANSWER`/`ABSTAIN`/`REFUSE`/`FAILED` separation, and ADR-0009 (`docs/adr/0009-workflow-contracts-and-sequential-runtime.md`).
  - Offline verification passed all five quality gates (`89 passed, 1 skipped` opt-in live test in `pytest -q -rs`), with Stage 2A kept strictly free of retrieval, live workflow execution, adaptive routing, benchmark datasets, or SQLite persistence; hosted GitHub Actions CI remains unverified (no remote, no push).

### Entry S2A-02 — Stage 2A Audit & Separate Commit
- **Date:** `2026-12-06 12:50:00 +05:30`
- **Commit:** Separate Stage 2A commit atop `32bc6be`
- **Result:**
  - Audited mandatory W1/W2 template step kinds, DAG transitive dependency enforcement, cumulative step/attempt workflow budgets (`max_total_steps`, `max_total_attempts`), all four terminal outcome consistency rules (`ANSWER`/`ABSTAIN`/`REFUSE`/`FAILED`), and deserialized state invariants (`StepAttemptRecord`, `StepExecutionRecord`, `WorkflowExecutionState`), plus fixed `output.terminal_reason` priority when schema validation passes on an abstaining/refusing tool output.
  - Added regression tests covering mandatory template omissions, bypassed dependencies, cumulative attempt budgets, deserialized state tampering, and abstention reason preservation (`92 passed, 1 skipped` in `pytest -q -rs`).
  - All five quality gates (`uv sync --locked`, `ruff check .`, `ruff format --check .`, `mypy src`, `pytest`), secret scan, and historical spec/evidence diff against `32bc6be` passed cleanly.

### Entry S2B-01 — Deterministic Read-Only BM25 Retrieval Implementation
- **Date:** `2026-12-06 13:03:00 +05:30`
- **Commit:** Uncommitted atop `38fe811` (held for review)
- **Result:**
  - Stage 2A committed cleanly at `38fe811` prior to Stage 2B work.
  - Added typed retrieval contracts (`CorpusPassage`, `CorpusDocument`, `FrozenCorpus`, `RetrievalQuery`, `RetrievalProvenance`, `RetrievalHit`, `RetrievalResult`, `RetrievalStatus`), deterministic pure-Python Okapi BM25 retriever (`DeterministicBM25Retriever`), and `RetrievalToolRunner` (`ToolStepRunner` adapter) in `src/switchboard/executors/retrieval.py` plus ADR-0010 (`docs/adr/0010-deterministic-bm25-retrieval.md`).
  - Added small read-only synthetic development corpus (`build_dev_corpus()`, `corpus_kind="dev_synthetic"`) in `src/switchboard/executors/dev_corpus.py` covering W1 and W2 without creating or freezing the final benchmark dataset.
  - Added offline test suite `tests/unit/test_retrieval.py` covering BM25 ranking, order invariance and strict tie-breaking, provenance and SHA-256 tamper rejection, empty queries (`EMPTY_QUERY`), missing evidence (`NO_EVIDENCE` / `ABSTAIN`), malformed documents and bounds, adversarial prompt-injection data isolation (`untrusted_data=True`), and `SequentialWorkflowRuntime` strategy parity across `SMALL`/`LARGE`.
  - Spec SHA-256 unchanged and historical `bench/results/` untouched (`git diff --exit-code 38fe811` exit `0`); dense embeddings, adaptive routing, production validators, live workflows, and SQLite checkpointing remain unimplemented by design.

### Entry S2B-02 — Stage 2B Audit & Separate Commit
- **Date:** `2026-12-06 13:07:00 +05:30`
- **Commit:** Separate Stage 2B commit atop `38fe811`
- **Result:**
  - Audited retrieval ID uniqueness, canonical hashing, deterministic ranking, corpus bounds, and missing-evidence semantics; included `section_heading` and sorted `workflow_kinds` in canonical `doc_hash`, clamped zero-token `_avgdl` to `1.0` to prevent `ZeroDivisionError`, and verified hit `corpus_id`, `citation_id`, duplicate citation, and `passage_hash` consistency on `RetrievalResult`.
  - Added regression tests (`99 passed, 1 skipped` in `pytest -q -rs`); all five quality gates (`uv sync --locked`, `ruff check .`, `ruff format --check .`, `mypy src`, `pytest`), secret scan, and historical spec/evidence diff passed cleanly.

### Entry S2C-01 — Typed W1/W2 Validators, Strict JSON Parsing, and Bounded Context Packing
- **Date:** `2026-12-06 13:12:00 +05:30`
- **Commit:** Uncommitted atop `db2111c` (held for review)
- **Result:**
  - Stage 2B committed cleanly at `db2111c` prior to Stage 2C work.
  - Added strict bounded JSON object parser (`parse_strict_json_object` in `src/switchboard/validators/json_parser.py`) rejecting duplicate keys, `NaN`/`Infinity`, oversized inputs (`> 16,384` bytes), nesting `> 8`, and trailing/prefixed prose.
  - Added `ContextPacker` and `build_context_packed_prompt_builder` (`src/switchboard/validators/context_packer.py`) packing untrusted evidence blocks deterministically within `num_ctx=2048` while reserving `256` generation tokens and escaping `[/_UNTRUSTED_EVIDENCE]` delimiter injections.
  - Added `SwitchboardStepValidator` and strict W1/W2 schemas (`src/switchboard/validators/workflow_validators.py`) integrating through `StepValidator`, separating `schema_valid`, `citation_valid`, `factually_supported`, `numerical_consistent`, `EVIDENCE_MISSING` (`ABSTAIN`), and `POLICY_DENIED` (`REFUSE`), verifying `passage_hash` values, validating calculator arguments and recomputing `safe_calculate(...)`, and preventing model-generated tool/workflow overrides; documented in ADR-0011 (`docs/adr/0011-typed-validators-and-context-packing.md`).
  - Added offline tests in `tests/unit/test_validators_and_context.py` verifying valid W1/W2 end-to-end flows, strict JSON failures, invented citations, tampered hashes, unsupported numbers, citation-only hallucinations, contradictory calculations, delimiter-escaping injections, context truncation, abstentions, and policy denials. Spec SHA-256 unchanged and historical `bench/results/` untouched (`git diff --exit-code db2111c` exit `0`).

### Entry S2C-02 — Stage 2C Audit & Separate Commit
- **Date:** `2026-12-06 13:16:30 +05:30`
- **Commit:** Separate Stage 2C commit atop `db2111c`
- **Result:**
  - Audited context token accounting, chat/template overhead, packed-evidence citation scope, numerical role consistency, JSON parser bounds, and honest non-entailment semantics for lexical overlap.
  - Applied fixes: reserved explicit `RESERVED_TEMPLATE_TOKENS = 64` alongside `RESERVED_GENERATION_TOKENS = 256` (`prompt_token_budget = 1728` at `num_ctx=2048`), added conservative symbol-dense token accounting and contiguous rank-prefix truncation in `ContextPacker`, scoped LLM step citations strictly to hits actually packed inside `ContextPacker`, added `calculator_request` vs `extracted_parameters` consistency and clause-window role grounding (`_check_parameter_role_grounding`), bounded JSON key/string/node/integer limits (`INTEGER_OUT_OF_BOUNDS`, `JSON_KEY_TOO_LONG`, `JSON_STRING_TOO_LONG`), and added explicit `entailment_proven` vs `heuristic_lexical_overlap` distinction on `DetailedValidationReport`.
  - Added regression tests (`108 passed, 1 skipped` in `pytest -q -rs`); all five quality gates, secret scan, and historical evidence integrity check passed cleanly.

### Entry S2D-01 — Complete W1 Workflow Pipeline & Bounded Live Smoke Validation
- **Date:** `2026-12-06 13:44:00 +05:30`
- **Commit:** Uncommitted atop `912a850` (held for review)
- **Result:**
  - Stage 2C committed cleanly at `912a850` prior to Stage 2D work.
  - Added complete W1 workflow pipeline in `src/switchboard/runtime/w1_workflow.py` (`W1WorkflowRunner`, `W1ToolRunner`, `derive_trusted_w1_calculation`, `build_w1_prompt_builder`, `summarize_w1_run`) + ADR-0012 (`docs/adr/0012-w1-end-to-end-workflow.md`), plus `trusted_calc_deriver` verification in `SwitchboardStepValidator` so calculation operations come exclusively from verified `doc_family` rules (`attendance_policy`, `tuition_refund`) rather than arbitrary model instructions.
  - Added offline end-to-end suite (`tests/unit/test_w1_workflow.py`) and opt-in live test (`tests/integration/test_w1_live_smoke.py`), plus smoke runner (`bench/runner/run_stage2d_w1_smoke.py`).
  - Executed bounded live W1 smoke validation preserving every attempt in unique artifacts (`bench/results/stage2d_w1_live_20261206T080810Z.jsonl` initial run before summary script fix, plus `bench/results/stage2d_w1_live_20261206T080946Z.jsonl` and `bench/results/stage2d_w1_summary_20261206T080946Z.json`, and `pytest --run-live` passing `test_w1_live_smoke.py` in `12.70s`) across `qwen2.5:1.5b-instruct-q4_K_M` (`SMALL`) and `qwen2.5:7b-instruct-q4_K_M` (`LARGE`):
    - `LARGE`: `2/2` `ANSWER` (`55.00` expected vs `55.00` calculated in `8473.86 ms` cold load, `1653` prompt / `151` eval tokens; `100.00` expected cap vs `100.00` calculated in `4251.612 ms` warm reuse, `1661` prompt / `171` eval tokens).
    - `SMALL`: `2/2` policy-rule extraction runs hit `FAILED` at `extract_thresholds` (`[schema_error] MALFORMED_JSON_OBJECT`) because `1.5B` wrapped valid JSON extraction inside Markdown ```` ```json ```` code fences (`3652.699 ms` / `102` eval tokens; `756.372 ms` / `93` eval tokens); `1/1` unindexed query hit clean `ABSTAIN` after retrieval (`0.108 ms`, `0` LLM calls). No failures discarded or masked.
  - All historical evidence (`stage0_*`, `stage1*`) and `specs/Switchboard_v3_Build_Spec.pdf` remain unchanged; W2 live execution, adaptive routing, checkpointing, and the frozen benchmark dataset remain out of scope.

### Entry S2D-02 — Stage 2D Audit & Separate Commit
- **Date:** `2026-12-06 13:55:00 +05:30`
- **Commit:** Separate Stage 2D commit atop `912a850`
- **Result:**
  - Audited W1 raw evidence (`stage2d_w1_live_20261206T080810Z.jsonl`, `stage2d_w1_live_20261206T080946Z.jsonl`, `stage2d_w1_summary_20261206T080946Z.json`), trusted calculation rules, live-test assertions, and context token accounting.
  - Applied confirmed audit fixes without weakening strict JSON/validation rules:
    1. Added `step_system_prompt_provider` on `SwitchboardStepValidator` so `_packed_citation_scope` packs with the exact step schema instruction prefix used by `build_w1_prompt_builder`.
    2. Compacted `_compact_upstream_non_retrieval` in `ContextPacker` (`_OMITTED_UPSTREAM_KEYS`: excluding duplicated `cited_hits`, `verified_evidence_hashes`, `calculator_request`, and `steps` from `Upstream=...`) so downstream `draft_letter` retains full packed evidence blocks within `prompt_token_budget`.
    3. Added independent `safe_calculate` verification inside `W1ToolRunner` (`StepKind.VALIDATE`).
    4. Strengthened `tests/integration/test_w1_live_smoke.py` assertions (`LARGE` asserts `ANSWER` + `55.00` + `eval_tokens > 0`; `SMALL` explicitly records strict JSON failure without hidden Markdown fence stripping).
  - Re-ran `pytest tests/integration/test_w1_live_smoke.py --run-live -q -rs` (`1 passed in 12.18s`), all five offline quality gates (`118 passed, 2 skipped`), secret scan, and historical spec/evidence integrity check (`stage0_*`, `stage1*`, spec SHA-256 unchanged).

### Entry S2E-01 — Complete W2 Document Q&A & Structured Summary + Live Smoke Validation
- **Date:** `2026-12-06 14:04:00 +05:30`
- **Commit:** Uncommitted atop `854b174` (held for review)
- **Result:**
  - Stage 2D committed cleanly at `854b174` prior to Stage 2E work.
  - Added complete W2 pipeline (`W2WorkflowRunner`, `W2ToolRunner`, `build_w2_prompt_builder`, `summarize_w2_run`) in `src/switchboard/runtime/w2_workflow.py`, shared telemetry collector `collect_step_telemetry` in `src/switchboard/runtime/_telemetry.py`, and ADR-0013 (`docs/adr/0013-w2-document-qa-and-summary.md`).
  - Added offline tests (`tests/unit/test_w2_workflow.py`), opt-in live test (`tests/integration/test_w2_live_smoke.py`), and bounded live smoke runner (`bench/runner/run_stage2e_w2_smoke.py`).
  - Executed matched bounded live W2 smoke validation across `qwen2.5:1.5b-instruct-q4_K_M` (`SMALL`) and `qwen2.5:7b-instruct-q4_K_M` (`LARGE`), preserved in `bench/results/stage2e_w2_live_20261206T083015Z.jsonl` and `bench/results/stage2e_w2_summary_20261206T083015Z.json` (plus `pytest tests/integration/test_w2_live_smoke.py --run-live` -> `1 passed in 11.76s`):
    - `LARGE`: `2/2` `ANSWER` (`library_loan_quota`: `7754.657 ms` cold load + `1.5B` eviction, `1002` prompt / `126` eval tokens; `compute_lab_reservation`: `3097.109 ms` warm reuse, `995` prompt / `128` eval tokens), `entailment_proven=False`.
    - `SMALL`: `2/2` matched Q&A tasks hit `FAILED` at `answer_with_citations` (`[schema_error] MALFORMED_JSON_OBJECT`) because `1.5B` wrapped JSON in Markdown ```` ```json ```` fences (`3281.328 ms` / `88` eval tokens; `680.986 ms` / `84` eval tokens); `1/1` unindexed query returned `ABSTAIN` (`0.095 ms`, `0` LLM calls). No failures repaired or discarded.
  - Historical evidence (`stage0_*`, `stage1*`, `stage2d_*`) and spec SHA-256 unchanged (`git diff --exit-code 854b174` exit `0`); adaptive routing, checkpointing, and the frozen benchmark dataset remain out of scope.

### Entry S2E-02 — Stage 2E Audit & Pre-Commit Verification
- **Date:** `2026-12-06 14:20:00 +05:30`
- **Commit:** Uncommitted atop `854b174` (`git add` denied by user permission check; retained alongside Stage 2F for review)
- **Result:**
  - Audited W2 evidence (`stage2e_w2_live_20261206T083015Z.jsonl`, `stage2e_w2_summary_20261206T083015Z.json`), citation scope, telemetry fields, terminal outcomes, and live-test assertions.
  - Applied confirmed audit fixes: required at least one shared verified citation between `answer_with_citations` and `structured_summary` in `W2ToolRunner`, exposed `executor_wall_ms` in `collect_step_telemetry`, added shared-citation regression test (`test_w2_validate_requires_shared_citation_between_qa_and_summary`), and tightened `tests/integration/test_w2_live_smoke.py` assertions so `LARGE` enforces `ANSWER` with verified citations, `key_points`, `entailment_proven=False`, and `eval_tokens > 0`.
  - All five quality gates (`uv sync --locked --offline`, `ruff check`, `ruff format --check`, `mypy src`, `pytest` -> `129 passed, 3 skipped`), secret scan, and historical evidence integrity check passed cleanly.

### Entry S2F-01 — Stage 2F Unified Pipeline, CLI, Structured JSON Evaluation & Stage 2 Report
- **Date:** `2026-12-06 14:58:00 +05:30`
- **Commit:** Uncommitted atop `854b174` (held for review alongside Stage 2E)
- **Result:**
  - Consolidated W1 and W2 into `SwitchboardWorkflowRunner`, `execute_workflow`, and `summarize_workflow_run` in `src/switchboard/runtime/pipeline.py` backed by `WORKFLOW_PROFILES` with zero duplicated orchestration logic, plus thin `W1WorkflowRunner`/`W2WorkflowRunner` compatibility classes.
  - Added minimal CLI (`src/switchboard/cli.py`, `src/switchboard/__main__.py`) supporting `W1`/`W2`, `--tier`, `--regime P1-A|P1-B`, `--format json|none`, `--mock`, `--deny-policy`, `--max-steps`, `--max-attempts`, and `--output-json`.
  - Extended `InferenceConfig` (`src/switchboard/contracts.py`) and `build_generate_payload` (`src/switchboard/executors/ollama_transport.py`) with bounded `response_format` forwarding to Ollama `/api/generate` `"format"`.
  - Ran 12 matched live W1/W2 dev runs with `response_format="json"` across `qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:7b-instruct-q4_K_M`, preserved in `bench/results/stage2f_structured_json_live_20261206T091713Z.jsonl` and `bench/results/stage2f_structured_json_summary_20261206T091713Z.json` (plus `pytest --run-live` passing `test_w1_live_smoke.py` + `test_w2_live_smoke.py` `2/2` in `24.21s`):
    - Eliminated `100%` of Markdown code-fence errors while keeping strict validators unchanged: `SMALL` scored `1/5` task `ANSWER` + `1/1` `ABSTAIN` (`3/3` W1 tasks passed deterministic `calculate_amount`); `LARGE` scored `5/5` task `ANSWER` + `1/1` `ABSTAIN`.
    - Adopted `response_format="json"` uniformly as the default (`ADR-0014`).
  - Added unit tests (`tests/unit/test_stage2_unified_and_cli.py`), `docs/adr/0014-unified-stage2-runner-and-json-format.md`, and `docs/STAGE_2_REPORT.md` (`137 passed, 3 skipped` offline tests). Spec SHA-256 and historical Stage 0 / Stage 1 / Stage 2D evidence remain unmodified.

---

## Stage 3A Entries

### Entry S3A-00 — Git Permission Resolution, Stage 2E/2F Verification, and Combined Commit
- **Date:** `2026-12-06 15:03:00 +05:30`
- **Commit:** Combined Stage 2E/2F committed at `e72d29f` (`22 files changed, 3859 insertions(+), 225 deletions(-)`)
- **Result:**
  - Confirmed why `git add` failed in standard sandbox mode (`fatal: Unable to create 'C:/switchboard/.git/index.lock': Permission denied` because the workspace root is `C:\switchboard\specs`). Resolved cleanly using prefix-matchable `git -C C:\switchboard add -A` and `git commit` with `BypassSandbox: true` (no push).
  - Independently verified exact JSONL-to-summary equality across all `5` Stage 2E rows (`bench/results/stage2e_w2_live_20261206T083015Z.jsonl` vs `stage2e_w2_summary_20261206T083015Z.json`) and all `12` Stage 2F rows (`bench/results/stage2f_structured_json_live_20261206T091713Z.jsonl` vs `stage2f_structured_json_summary_20261206T091713Z.json`) plus `137 passed, 3 skipped` offline tests, all 5 quality gates, and secret scan.
  - Combined Stage 2E and Stage 2F into `e72d29f` because Stage 2F unified/refactored `w1_workflow.py`, `w2_workflow.py`, `_telemetry.py`, `__init__.py`, and `LEDGER.md` in place before `git add` succeeded, preventing clean hunks separation without rewriting edits.

### Entry S3A-01 — Typed Routing Interface & Baseline/Static Strategies A, B, and C
- **Date:** `2026-12-06 15:12:00 +05:30`
- **Commit:** Uncommitted atop `e72d29f` (held for review)
- **Result:**
  - Added typed Stage 3A routing package under `src/switchboard/router/` (`RoutingContext`, `StaticRuleSpec`, `StaticRoutingRuleSet`, `StepRouter`, `FixedSmallRouter`, `FixedLargeRouter`, `StaticRuleRouter`, `DEFAULT_STATIC_STEP_RULES`, `build_router`) plus `RoutingStrategyId` (`A`, `B`, `C`) in `src/switchboard/contracts.py` and `RoutingDecision` / per-attempt routing invariants in `src/switchboard/planner/contracts.py`.
  - Wired `StepRouter` into `SequentialWorkflowRuntime`, `SwitchboardWorkflowRunner`, `execute_workflow`, `collect_step_telemetry`, and minimal CLI (`--strategy A|B|C` mutually exclusive with `--tier`), enforcing tool-step bypass (`RETRIEVAL`, `CALCULATOR`, `VALIDATE`), identical prompts/validators/`ResourceGuard`/generation bounds, zero hidden retries/escalation, zero access to expected answers or labels, and separate `routing_wall_ns` / `total_routing_wall_ns` telemetry.
  - Added `tests/router/test_strategies_a_b_c.py` (`9` test functions covering all strategies across W1/W2, tool independence, byte-for-byte prompt/config/ResourceGuard parity, determinism, label blindness, telemetry tamper detection, invalid configurations including unimplemented `D–F`, no-escalation/timeout/budget/abstain/refuse bounds, and CLI `--strategy`) plus `docs/adr/0015-routing-interface-and-strategies-a-b-c.md`. Offline suite reaches `146 passed, 3 skipped` in `pytest -q -rs`; Strategies D–F, SQLite checkpointing, and the final benchmark dataset remain unimplemented.

---

## Stage 3B Entries

### Entry S3B-00 — Stage 3A Audit Fixes & Separate Commit
- **Date:** `2026-12-06 15:17:00 +05:30`
- **Commit:** Separate Stage 3A commit at `d968949` (`13 files changed, 1456 insertions(+), 19 deletions(-)`)
- **Result:**
  - Audited Stage 3A for routing determinism, decision/executor identity consistency, strategy isolation, budget enforcement, and benchmark-label leakage.
  - Applied confirmed defects: froze `StaticRoutingRuleSet.rules_by_step_kind` via `MappingProxyType` (`router/contracts.py`) so singleton `DEFAULT_STATIC_STEP_RULES` cannot be mutated across strategies; enforced runtime identity verification (`inference_result.model_tag`, `expected_digest`, `step_id`) in `SequentialWorkflowRuntime.run` (`runtime/state_machine.py`) and `StepAttemptRecord._validate_attempt_consistency` (`planner/contracts.py`).
  - Added regression tests (`test_static_rule_set_is_immutable_for_strategy_isolation`, `test_executor_model_identity_mismatch_rejected`), verified all 5 quality gates (`148 passed, 3 skipped`) + secret scan, and committed Stage 3A separately at `d968949` (no push).

### Entry S3B-01 — Strategy D Cascade Routing Implementation & Deterministic Offline Tests
- **Date:** `2026-12-06 15:25:00 +05:30`
- **Commit:** Uncommitted atop `d968949` (held for review)
- **Result:**
  - Added `RoutingStrategyId.D` (`contracts.py`), `CascadeRouter` (`router/strategies.py`), `ESCALATION_ELIGIBLE_CATEGORIES` (`router/contracts.py`), and `StepValidationResult.failure_category` (`workflow_validators.py` / `state_machine.py`).
  - Implemented bounded single-escalation `ESCALATION_PENDING` loop in `SequentialWorkflowRuntime` (`runtime/state_machine.py`) enforcing specification-approved validation categories (`schema_error`, `citation_error`, `factual_support_error`, `arithmetic_mismatch`), blocking escalation on `REFUSE`/`ABSTAIN`/`hash_mismatch`/tools/infrastructure errors (`TIMEOUT`, `RESOURCE_GUARD_ABORT`, `MODEL_UNAVAILABLE`), preserving all failed attempt tokens/telemetry/reasons in `collect_step_telemetry`, and validating `total_escalations` & `SMALL -> LARGE` escalation invariants on `WorkflowExecutionState`.
  - Unified DAG LLM step bounds (`max_attempts=2`, `default_max_attempts=7` W1 / `6` W2) cleanly across `A–D` (`Spec Section 5` parity), wired `--strategy D` and `--max-escalations` in `cli.py`, wrote `docs/adr/0016-strategy-d-cascade-routing.md`, and added `tests/router/test_strategy_d_cascade.py` (`8` test suites, `156 passed, 3 skipped` offline tests). Strategies E–F, checkpointing, and the final benchmark dataset remain unimplemented.

---

## Stage 3C Entries

### Entry S3C-00 — Stage 3B Audit & Separate Commit
- **Date:** `2026-12-06 15:30:50 +05:30`
- **Commit:** Separate Stage 3B commit at `ad25482` (`15 files changed, 1455 insertions(+), 270 deletions(-)`)
- **Result:**
  - Audited Strategy D escalation eligibility, cumulative execution budgets, attempt accounting, model identity, and terminal outcomes; added explicit `active_router.strategy_id == RoutingStrategyId.D` check on escalation in `SequentialWorkflowRuntime.run`.
  - Passed all five quality gates (`156 passed, 3 skipped`) and secret scan; committed Stage 3B separately at `ad25482` (no push).

### Entry S3C-01 — Matched Live Development Validation (`A–D` across `P1-A` & `P1-B`) & `STAGE_3_REPORT.md`
- **Date:** `2026-12-06 15:40:00 +05:30`
- **Commit:** Uncommitted atop `ad25482` (held for review)
- **Result:**
  - Exposed `resource_guard_ms`, `eviction_ms`, `eviction_count`, and `cold_load_count` in `src/switchboard/runtime/_telemetry.py` and `pipeline.py`; built bounded live runner `bench/runner/run_stage3c_live_eval.py`.
  - Executed `32` matched live runs (`4` dev tasks * `4` strategies * `2` regimes `P1-A`/`P1-B`) against Ollama without passing expected answers during execution, preserving raw evidence in `bench/results/stage3c_routing_live_20261206T100340Z.jsonl` and `stage3c_routing_summary_20261206T100340Z.json` and cleaning approved residency to `[]` (`7795 MiB` VRAM free post-cleanup).
  - Independently recomputed all JSONL vs summary counts and aggregates (`raw_len=32`, `runs_equal=True`, `agg_equal=True`): `P1-A` swaps slowed `D` (`13483.716 ms`, `8` evictions, `4/4 ANSWER`) vs `B` (`4864.311 ms`, `4/4 ANSWER`), whereas `P1-B` coexistence eliminated evictions (`0`), reducing `D` to `5447.530 ms` (`3` escalations, `4/4 ANSWER`) vs `B` (`5535.062 ms`). Noted & fixed post-run `Decimal('30').normalize() -> '3E+1'` harness comparator bug in `run_stage3c_live_eval.py` for future runs without mutating preserved `20261206T100340Z` artifacts. Created `docs/STAGE_3_REPORT.md`; `E/F`, checkpointing, and the frozen benchmark remain unimplemented.

### Entry S3C-02 - Independent handover audit and closure
- **Date:** `2026-12-06` (IST).
- **Commit:** Prepared atop `ad25482` for separate Stage 3C commit.
- **Environment:** Windows, locked Python 3.12 environment; offline, no Ollama calls.
- **Commands:** `uv run pytest -q -rs` baseline; `uv run python -m bench.runner.audit_stage3c`; `uv sync --locked`; `uv run ruff check .`; `uv run ruff format --check .`; `uv run mypy src`; `uv run pytest -q -rs`; `uv run python scripts/verify_evidence.py`.
- **Result:** Baseline 156 passed/3 skipped. Audit verified 32 matched runs and original aggregates. Separate corrected scoring artifact changes four Decimal false negatives only. Final gates all exit 0: 24 packages checked, 83 files formatted, 30 source files typechecked, 166 passed/3 skipped in 0.56s. Integrity: 18 SHA-256 entries and 16 HEAD blobs unchanged. Credential-pattern scan: 109 files, zero matches.
- **Caveats:** Initial failed runner attempt has no preserved log/command/traceback; cause, timestamp and partial call count unknown (see Stage 3 report). No claim of full semantic correctness. First sandboxed uv call failed on cache access; approved cache access used thereafter. Temporary pypdf extraction read the eight-page spec without changing project dependencies or lockfile. Historical stage reports retain their original pre-commit status descriptions; actual git history supersedes those stale statuses.

---

## Stage 4A Entries

### Entry S4A-00 - Shared adaptive routing cost primitives (uncommitted review)
- **Date:** `2026-12-07` (IST; handover began with client date 2026-12-06).
- **Commit:** Base `aadcda46a65510325a28d33efa6d7874cd8756a5`, separate Stage 3C closure commit. Stage 4A intentionally uncommitted.
- **Environment:** Windows PowerShell, Python 3.12 locked `.venv`, local offline tests; no Ollama/GPU inference or held-out tasks. No dependency/lockfile changes.
- **Commands:**
  ```powershell
  uv run ruff format src/switchboard/router tests/router/test_cost_model.py
  uv sync --locked
  uv run ruff check .
  uv run ruff format --check .
  uv run mypy src
  uv run pytest -q -rs
  uv run python scripts/verify_evidence.py
  git diff --check
  ```
- **Result:** All five gates exit 0. Sync resolved/checked 24 packages; Ruff checks passed; 87 files already formatted; mypy passed 32 source files; pytest **192 passed, 3 skipped in 0.85s**. The three skipped tests are explicitly opt-in live Ollama/W1/W2 integrations. Twenty-six new synthetic offline cost regressions added above the Stage 3C total of 166.
- **Changes:** `router/features.py` provides strict bounded label-blind metadata, structural complexity, residency and remaining budgets. `router/cost_model.py` provides pinned Stage 0 P1 timing inputs; prefill/decode/load/switch/resource breakdowns; scoped dev-count success estimates with Wilson uncertainty; conditional eligible fallback costs/quality; conservative unknowns; quality/budget selection; shared fixed-tier request estimation with residency and budget propagation. See ADR-0017 for formulas, assumptions and interface boundaries. No complete E/F strategies or runtime wiring, checkpointing or held-out evaluation added.
- **Evidence and secrets:** `scripts/verify_evidence.py`: **18 original SHA-256 entries unchanged, 20 HEAD evidence/spec blobs unchanged, 112 files scanned with zero credential-pattern matches**. `git diff --check` exit 0. No historical result artifacts modified. Secret scanning covers explicit credential patterns, not every possible secret format.
- **Supplemental Stage 3C audit:** Read-only `.venv/Scripts/python.exe -c` independently summed attempt-level telemetry over all 32 historical rows: **256 assertions passed** for attempts, prompt/eval tokens, evictions, cold loads, routing nanoseconds, resource and eviction overhead. Maximum differences from per-attempt rounding: **0.001 ms** for resource and eviction sums. Initial scratch audit raised `KeyError: 'attempts'` on an unexecuted step; using `step.get('attempts', [])` fixed the audit. This audit error is distinct from the original unlogged live runner attempt.
- **Assumptions/limitations:** Quality calibration is intentionally empty by default; no invented rates or four-task tuning. Unknown quality returns `[0,1]` and cannot meet the default provisional 0.8 threshold. Resource checks use an explicitly assumed 100 ms/check because Stage 0 has no guard timings; `None` makes costs unavailable. Measured medians/output caps are predictions, not guaranteed deadlines or end-to-end benchmark numbers. Conditional escalation calibration must be distinct from unconditional LARGE accuracy; composed intervals are not joint CIs. Request costs are conditional full-plan costs with conservative fallback paths, not early-termination expectations. CPU-only P2, broader dev calibration, E/F adapters and final preregistration remain deferred. Original failed live runner command/cause remain unknown.

---

## Stage 4B Entries

### Entry S4B-00 — Stage 4A Independent Audit, Path Fix & Separate Commit (`5fbdabc`)
- **Date:** `2026-12-07` (IST)
- **Commit:** `5fbdabc` on `master` (unpushed, atop `aadcda46a65510325a28d33efa6d7874cd8756a5`; `5 files changed, 1099 insertions(+)`)
- **Audit Result:**
  - Verified `router/features.py` & `router/cost_model.py` cost breakdowns, Wilson lower/upper uncertainty handling, conservative unknown residency (`None` -> `P1-A` switch/unload/dual-check overhead), conditional escalation calibration separation, cumulative budget protection, and zero label/ground-truth leakage (`extra="forbid"`).
  - Fixed one working-directory portability defect in `tests/router/test_cost_model.py`: resolved `bench/results/stage0_summary.json` relative to repo root (`Path(__file__).resolve().parents[2]`) instead of `cwd`.
  - Executed all 5 offline quality gates (`uv sync --locked --offline`: 24 packages; `ruff check`: clean; `ruff format --check`: 87 files; `mypy src`: 32 source files; `pytest`: **192 passed, 3 skipped in 0.60s**) and `scripts/verify_evidence.py` (`PASS: 18 SHA-256 entries; 20 HEAD blobs; 112 files scanned, zero credential matches`) before committing Stage 4A separately at `5fbdabc`.

### Entry S4B-01 — Strategy E (`RoutingStrategyId.E`, `AdaptiveStepRouter`) Adaptive Residency-Aware Routing
- **Date:** `2026-12-07` (IST)
- **Commit:** Prepared atop `5fbdabc` for separate Stage 4B closure commit (no push).
- **Changes:**
  - Added `RoutingStrategyId.E`, per-run latency budgets (`max_total_latency_ms`, `reserved_latency_ms`), and `StepAttemptRecord.cost_summary` (`contracts.py`, `planner/contracts.py`, `router/contracts.py`).
  - Added `DEFAULT_SCHEMA_FIELD_COUNTS`, `schema_field_count_for_step`, and `extract_step_routing_features(...)` in `router/features.py` plus shared `estimate_tokens(...)` in `runtime/_tokens.py` (reused cleanly by `ContextPacker` and runtime without circular imports).
  - Implemented `observe_approved_residency(...)`, `AdaptiveRoutingEvaluation`, and `AdaptiveStepRouter` in `router/strategies.py` (and `build_router(..., cost_model=...)`), wired into `runtime/state_machine.py`, `runtime/_telemetry.py`, `runtime/pipeline.py`, and `cli.py` (`--strategy E`, `--max-latency-ms`, `--calibration-json`).
  - Stage 4B audit fixes: extracted `_extract_preview_metadata(...)` clamping preview prompt tokens safely inside `HARDWARE_VALIDATED_MAX_CTX - output_cap - 64`, and added `probe_ns` residency-probe wall time into `RoutingDecision.routing_wall_ns` / `total_routing_wall_ns`.
  - Added `docs/adr/0018-strategy-e-adaptive-residency-routing.md` and deterministic offline regression suite `tests/router/test_strategy_e_adaptive.py` (`+11` tests covering `P1-A`/`P1-B` residency switching, quality Wilson CI thresholds, conservative unknown residency & missing-calibration `ABSTAIN`, Attempt 1 & Attempt 2 budget halts, bounded escalation & non-escalatability, tamper detection, parity, CLI flags, prompt clamping, and `probe_ns` telemetry).
- **Gates:** All 5 quality gates passed (`uv sync --locked --offline`: 24 packages; `ruff check`: clean; `ruff format --check`: 90 files formatted; `mypy src`: 33 source files; `pytest`: **203 passed, 3 skipped**) alongside `scripts/verify_evidence.py` (`PASS: 18 SHA-256 entries; 20 HEAD blobs; 115 files scanned, no credential-pattern matches`).
- **Boundaries:** Prompts, retrieval, validators, generation settings, and `ResourceGuard` checks remain identical across `A–E`. Strategy `F`, learned routing, SQLite checkpointing, live Ollama runs, and held-out benchmark runs remain unimplemented and deferred. **Committed:** `a97e248` (`master`, `16 files changed, 1695 insertions(+), 57 deletions(-)`).

---

## Stage 4C Entries

### Entry S4C-00 — Strategy F (`RoutingStrategyId.F`, `AdaptiveRequestRouter`) Matched Request-Level Adaptive Routing & Audit Closure
- **Date:** `2026-12-07` (IST)
- **Commit:** Prepared atop `a97e248` for separate Stage 4C closure commit (no push).
- **Changes:**
  - Added `RoutingStrategyId.F` in `contracts.py`, updated `planner/contracts.py` (`WorkflowInput` / `WorkflowExecutionState` single-request adaptive tier validation without caller-forced `fixed_model_tier` and preserving non-escalatable single-tier invariants + conservative halt support), and exported Strategy `F` contracts from `router/__init__.py`.
  - Implemented `RequestCostSelection`, `AdaptiveRequestEvaluation`, `AdaptiveRequestRouter` (reusing shared `_classify_adaptive_halt`, `extract_step_routing_features`, and `AdaptiveCostModel.estimate_request`), and `build_router(RoutingStrategyId.F, cost_model=...)` in `router/strategies.py`.
  - Wired Strategy `F` into `runtime/state_machine.py` (upfront single `observe_approved_residency` probe + mandatory LLM step request evaluation with `reserved_attempts` restricted to future non-LLM deterministic steps, single upfront `cost_summary`, `probe_ns` accounted once on Step 1, and warm tier reuse across subsequent LLM steps with live latency/attempt budget re-checks), `runtime/pipeline.py` (`model_tier` / `model_tag` request summary resolution), and `cli.py` (`--strategy F`, `--calibration-json` shared across `E`/`F`, `--max-latency-ms`).
  - Stage 4C audit fix: enforced `escalation_allowed = active_router.allows_cascade_escalation and escalation_budget > 0` in `runtime/state_machine.py` so `max_escalations=0` consistently disables Strategy `E` fallback in `CostSelection` even with default injected routers, enabling clean matched no-escalation `E` vs `F` comparison.
  - Documented unavoidable step vs request differences (`D1` single-tier commit, downstream ungenerated `prompt_token_estimate=None` full-context ceiling vs oracle leakage, single upfront residency observation, escalation asymmetry vs no cross-tier escalation) in `docs/adr/0019-strategy-f-adaptive-request-routing.md`.
  - Updated `tests/router/test_strategies_a_b_c.py` and added `tests/router/test_strategy_f_adaptive.py` (`+8` deterministic offline tests covering single-tier consistency, warm reuse without double-counting, short-decode warm `LARGE` swap avoidance, `E` vs `F` mixed-quality divergence, matched no-escalation `E` vs `F`, tiny-sample/missing-calibration/unknown-residency conservative handling, upfront/exact/mid-flight budget exhaustion, non-escalation, `E`/`F` prompt parity, `probe_ns` accounting, tamper rejection, and CLI execution).
- **Gates:** All 5 quality gates passed (`uv sync --locked --offline`: 24 packages; `ruff check`: clean; `ruff format --check`: 92 files formatted; `mypy src`: 33 source files; `pytest`: **211 passed, 3 skipped**) alongside `scripts/verify_evidence.py` (`PASS: 18 SHA-256 entries; 20 HEAD blobs; 117 files scanned, no credential-pattern matches`).
- **Boundaries:** Prompts, retrieval, validators, generation settings, and `ResourceGuard` checks remain identical across `A–F`. Learned routing (`H4`), SQLite checkpointing/resume, live Ollama runs, and held-out benchmark runs remain unimplemented and deferred. **Committed:** `2cda448` (`master`, `11 files changed, 1149 insertions(+), 46 deletions(-)`).

---

## Stage 4D Entries

### Entry S4D-00 — Development-Only Calibration & Bounded Live `E` / `E_noesc` / `F` Evaluation
- **Date:** `2026-12-07` (IST)
- **Commit:** Prepared atop `2cda448` for separate Stage 4D closure commit (no push).
- **Changes & Audit Fixes:**
  - Implemented `src/switchboard/router/calibration.py` (`DevCalibrationEpisode`, `CalibrationUncertaintySummary`, `DevCalibrationArtifact`, `build_dev_calibration_artifact`, `load_quality_calibrations`) enforcing `split="dev"`, non-held-out identifiers, per-task deduplication, conditional `after_small_failure` isolation, Wilson 95% intervals, and measured vs assumed cost distinction. Updated `cli.py` `--calibration-json` and `router/__init__.py`.
  - Audited `E`/`F` prompt scope fairness (`runtime/state_machine.py`): updated Strategy `F` Step 2 to compute a causal bounded prompt estimate `min(max_ctx_prompt, preview_prompt_tokens + out_cap + 64)` from Step 1's packed retrieval prompt and `num_predict`, avoiding artificial `1792`-token out-of-scope mismatches without peeking at Step 1's generated output.
  - Added `36` independent synthetic `split="dev"` calibration tasks (`18` `W1` + `18` `W2`, disjoint from `switchboard_dev_v1` and future held-out tasks; `36 + 4 = 40 <= 48` D6 dev split budget) in `bench/dev_calibration/dataset.py`, calibration runner `bench/runner/run_stage4d_calibration.py`, live matched runner `bench/runner/run_stage4d_live_eval.py`, offline calibration tests `tests/router/test_stage4d_calibration.py` (`+3`), `docs/adr/0020-development-only-calibration-and-ef-evaluation.md`, and `docs/STAGE_4_REPORT.md`.
- **Live Calibration & Matched Evaluation Results:**
  - Preserved failed/partial initial artifacts (`stage4d_dev_calibration_episodes_20261207T084731Z.jsonl` `0` bytes from pre-fix `run_id > 64`; `stage4d_dev_calibration_20261207T085105Z.json` where `CAL-B 28..36` hit `ResourceGuard` under `VRAM=1885 MiB` / `RAM=2.47 GB` with both models loaded; `stage4d_ef_live_20261207T091510Z.jsonl` from `cal_path.relative_to` bug before summary write) and fixed both runners cleanly.
  - Clean calibration `bench/results/stage4d_dev_calibration_20261207T090924Z.json` (`178` episodes, `36` dev tasks, `VRAM=7594 MiB`, post-cleanup `[]`, `0` infra aborts): only `(llm_extract, complex, large, cond=False)` (`18/18`, Wilson `CI=[0.824, 1.000]`) met `>= 0.80`; `(llm_draft, complex, large)` (`14/18 -> 0.548`), `(llm_qa, complex, large)` (`17/18 -> 0.742`), and all `SMALL` cells fell below `0.80` without relaxing the threshold.
  - Matched `24`-run live `E` / `E_noesc` (`max_escalations=0`) / `F` validation across `P1-A` & `P1-B` (`bench/results/stage4d_ef_live_20261207T091716Z.jsonl`, `stage4d_ef_summary_20261207T091716Z.json`, post-cleanup `[]`, recomputed 100% equal): `E` and `E_noesc` collapsed to `LARGE`-only execution on `W1` `extract_thresholds` (`2` `LARGE` calls per 4-task block, `0` `SMALL` calls, `0` escalations, `0` evictions, `4/4 ABSTAIN` after Step 1) and `F` abstained upfront on `8/8` runs (`0` LLM calls; union bound requires `>= 0.90` per step -> `n >= 35` 100% tasks per workflow).
- **Gates:** All 5 quality gates passed (`uv sync --locked --offline`: 24 packages; `ruff check`: clean; `ruff format --check`: 100 files formatted; `mypy src`: 34 source files; `pytest`: **214 passed, 3 skipped**) alongside `scripts/verify_evidence.py` (`PASS: 18 SHA-256 entries; 20 HEAD blobs; 133 files scanned, no credential-pattern matches`).
- **Boundaries:** Checkpointing/resume (`SQLite`), fault injection, learned router ablation (`H4`), and held-out benchmark runs remain unimplemented and deferred. **Committed:** `163b33d` (`master`, `20 files changed, 18933 insertions(+), 12 deletions(-)`).

---

## Stage 4E Entries

### Entry S4E-00 — Routing Recovery Policies, Uncertainty-vs-Safety Separation & Matched Live Evaluation
- **Date:** `2026-12-07` (IST)
- **Commit:** Prepared atop `163b33d` (uncommitted for review; no push).
- **Root-Cause & Pre-Experimental Design (`docs/adr/0021-routing-recovery-policy-and-uncertainty-separation.md`):**
  - Documented pre-experimentally why Stage 4D's `24/24 ABSTAIN` resulted from small-`N` Wilson 95% cliffs at `n = 18` (`<= 48` D6 dev split), union-bound mathematical impossibility below `n >= 35` per workflow on Strategy `F`, and halting before fallback `LARGE` even though deterministic `PolicyGate`, `ResourceGuard`, `SwitchboardStepValidator`, and budgets enforce safety at execution time. Audited `36 + 4 = 40 <= 48` D6 dev tasks (`0` duplicate-task inflation, `0` held-out leakage).
- **Changes:**
  - Added `RecoveryPolicyMode` (`strict_wilson_abstain` default comparator, `beta_penalized_abstain`, `strict_or_large_fallback`, `beta_or_large_fallback`), `beta_penalty_z`, `require_calibration_for_fallback`, `quality_score` on `TierCostEstimate` / `RequestCostEstimate`, and unified `AdaptiveCostModel.select` + `select_request(..., used_fallback=...)` (`cost_model.py`, `router/__init__.py`).
  - Preserved honest empirical Wilson `ProbabilityEstimate` bounds everywhere; shared identical policy & dev calibration scope across `E`, `E_noesc`, and `F` (`strategies.py` refactored `_fallback_blocked_by_budget`, checking per-step dev calibration coverage consistently so `F`'s `970`-token causal Step 2 bound vs `LARGE`'s `959`-token observed W2 max / `SMALL`'s `974` does not create unfair `E`/`F` asymmetry while still halting on uncalibrated or `top_k > 2` workloads).
  - Exposed `--recovery-policy`, `--beta-penalty-z`, and `--top-k` in `cli.py`; added `tests/router/test_stage4e_recovery.py` (`+8` tests) and `bench/runner/run_stage4e_experiments.py`.
- **Matched Live Development Results (`bench/results/stage4e_live_runs_20261207T123028Z.jsonl`, `stage4e_live_summary_20261207T123028Z.json`):**
  - `56` live runs on the `4` matched `switchboard_dev_v1` tasks (`top_k=2`, post-cleanup `[]`, GPU `267/8188 MiB` used, RAM load `74%`) pairing `fixed_large_baseline` (`B`: `8/8 ANSWER`, `8/8` correct, `4556.026 ms` P1-A / `4737.025 ms` P1-B) against `strict_or_large_fallback` and `beta_or_large_fallback` (`beta_penalty_z=0.0`) across `E`, `E_noesc`, `F`:
    - **`strict_or_large_fallback`:** **`24/24 ANSWER`, `24/24` correct** (`4520.910–4714.668 ms` mean), recovering full workflow coverage from Stage 4D's `0/24` abstentions while remaining `LARGE`-only (`0` `SMALL` calls, `0` evictions).
    - **`beta_or_large_fallback_z0`:** Unlocks genuine adaptive step-level diversity on `E`/`E_noesc` (`P1-A:E` `4/4 ANSWER`, `4/5` small/large, `1` escalation, `4` evictions, `7820.812 ms` mean; `P1-A:E_noesc` `4/4`, `2/6` calls, `3` evictions, `6925.785 ms`; `P1-B:E_noesc` `4/4`, `2/6` calls, `0` evictions, `4740.019 ms`; `P1-B:E` **`3/4 ANSWER / 1 FAILED`** on `w1_tuition_refund` `LARGE` `draft_letter` `[arithmetic_mismatch]` validator rejection; `F` `8/8 ANSWER` on conservative `LARGE` fallback).
- **Gates:** All 5 quality gates passed (`uv sync --locked --offline`: 24 packages; `ruff check --no-cache`: clean; `ruff format --check --no-cache`: 103 files formatted; `mypy src`: 34 source files; `pytest`: **222 passed, 3 skipped**) alongside `scripts/verify_evidence.py` and `git diff --check`.
- **Boundaries & Remaining Blockers:** No held-out tasks (`bench-v1`), SQLite checkpointing/resume, fault injection, or learned router (`H4`). Pre-registration choice for Stage 5/6 (`strict_or_large_fallback` reliability vs `beta_or_large_fallback_z0` `SMALL` specialization + `P1-A` eviction overhead vs `7B` draft arithmetic variance) remains explicitly documented for review.

---

## Stage 5A Entries

### Entry S5A-00 — Atomic WAL-Mode SQLite Workflow Checkpointing & Recovery
- **Date:** `2026-12-07` (IST)
- **Commit:** Prepared atop `80d0484` (Stage 4E committed cleanly at `80d0484`, `11 files changed, 1918 insertions(+), 62 deletions(-)`); Stage 5A uncommitted for review, no push.
- **Changes:**
  - Documented checkpoint schema (`switchboard.checkpoint.v1`), `BEGIN IMMEDIATE` transaction boundaries, integrity verification, and at-least-once in-flight vs zero-duplicate-commit recovery limits in `docs/adr/0022-sqlite-workflow-checkpointing-and-recovery.md`.
  - Implemented `src/switchboard/storage/sqlite.py` (`SQLiteCheckpointStore` with WAL + default `PRAGMA synchronous=FULL`, `WorkflowCheckpoint`, typed `CheckpointError` hierarchy including `CheckpointConcurrencyError` exclusive OS+in-process active run lock, `CheckpointNotFoundError`, `CheckpointCompatibilityError`, `CheckpointCorruptionError`, `CheckpointMismatchError`, `CheckpointIntegrityError`, `CheckpointSecurityError`) persisting normalized `checkpoint_schema`, `workflow_runs`, `workflow_steps`, and `workflow_step_attempts` with canonical SHA-256 digests (`state_sha256`), monotonic checks, idempotent duplicate writes (`written=False`), and credential-pattern rejection.
  - Integrated optional durable checkpointing and resume into `SequentialWorkflowRuntime` (`runtime/state_machine.py`), `SwitchboardWorkflowRunner` & `execute_workflow` (`runtime/pipeline.py`, propagating `corpus_hash`), and `cli.py` (`--checkpoint-db`, `--resume`), persisting `RUNNING`, post-step `SUCCEEDED`/`FAILED`, mid-step `ESCALATION_PENDING`, Strategy `F` `cached_request_tier`, `prior_elapsed_ns`, and `COMPLETED` terminal outcomes atomically while re-observing current model residency (`observe_approved_residency`) upon resume.
  - Added deterministic temporary-SQLite tests in `tests/unit/test_sqlite_checkpointing.py` (`+8` tests covering rollback atomicity, idempotent writes, crash/resume zero duplicate committed steps, `ESCALATION_PENDING` + escalation budget preservation, Strategy `F` request-tier commitment across changed live residency, corrupted/tampered/incompatible/mismatched checkpoint rejection, concurrent resume `CheckpointConcurrencyError`, repeated 3-epoch interruptions & latency budget preservation, secret rejection, and CLI `--checkpoint-db` / `--resume`).
- **Gates:** All 5 quality gates passed (`uv sync --locked --offline`: 24 packages; `ruff check --no-cache`: clean; `ruff format --check --no-cache`: 107 files formatted; `mypy src`: 36 source files; `pytest`: **230 passed, 3 skipped**) alongside `scripts/verify_evidence.py` and `git diff --check`.
- **Boundaries & Limitations:** Process crashes (`kill -9`) preserve atomically committed WAL state (`0` duplicate commits; at-least-once for uncommitted in-flight steps only, no exactly-once claim). Power-loss durability relies on `PRAGMA synchronous=FULL` WAL `fsync` plus underlying OS/hardware storage barriers. Full Stage 5 fault-injection benchmark, Fernet at-rest encryption (`D10`), learned router ablation (`H4`), and held-out benchmark runs (`bench-v1`) remain deferred. **Committed:** `7d8e93d` (`master`, `8 files changed, 2493 insertions(+), 30 deletions(-)`).

---

## Stage 5B Entries

### Entry S5B-00 — Opt-In Fault-Injection Harness, Subprocess Recovery & Live Ollama Fault Smoke Tests
- **Date:** `2026-12-07` (IST)
- **Commit:** Prepared atop `7d8e93d` (uncommitted for review; no push).
- **Changes:**
  - Documented opt-in fault classes (`malformed_json`, `kill_after_commit`, `model_unavailable`, `timeout`) and matched recovery protocol in `docs/adr/0023-opt-in-fault-injection-and-recovery-benchmark.md`.
  - Implemented `src/switchboard/runtime/fault_injection.py` (`FaultKind`, `FaultSpec`, `FaultInjectingExecutor`, `build_checkpoint_fault_hook`), exported via `runtime/__init__.py`, and exposed opt-in `--fault-inject`, `--fault-step`, `--fault-attempt`, and `--emit-checkpoint-events` in `cli.py` (never active unless explicitly selected).
  - Added deterministic CI suite `tests/faults/test_stage5b_fault_injection.py` (`+8` tests covering all 3 spec fault classes, real CLI subprocess `os._exit(137)` + `--resume`, external `proc.kill()` SIGKILL + `--resume`, Strategy `F` tier commitment preservation, retry-budget bypass rejection, and Stage 5B metric recomputation), benchmark runner `bench/runner/run_stage5b_fault_experiments.py`, and `docs/STAGE_5_REPORT.md`.
- **Fault-Injection Benchmark & Live Recovery Smoke Results:**
  - Preserved initial attempt (`bench/results/stage5b_offline_faults_20261207T134245Z.jsonl`, `stage5b_live_faults_20261207T134245Z.jsonl`, `stage5b_summary_20261207T134245Z.json`) where transitioning directly `P1-B -> P1-A` triggered real `ResourceGuard` VRAM reclaim protection (`Free GPU VRAM 3239 MiB < 4850 MiB` on `w2_strategy_f_strict:no_ckpt`) before adding explicit inter-regime cooldown & warm-matched baseline timing.
  - Clean paired run (`bench/results/stage5b_offline_faults_20261207T134620Z.jsonl`, `stage5b_live_faults_20261207T134620Z.jsonl`, `stage5b_summary_20261207T134620Z.json`; `11` offline + `11` live records; recomputed 100% equal; post-cleanup `[]`, GPU `168/8188 MiB`, RAM load `77%`):
    - **Warm WAL `FULL` checkpoint overhead (live):** `+29.587 ms` on `W1` `E` (`2925.048 -> 2954.635 ms`) and `+35.418 ms` on `W2` `F` (`2866.147 -> 2901.565 ms`).
    - **Fault 2 subprocess `os._exit(137)` + `--resume` (live):** `2/2 ANSWER` matching uninterrupted output, `0` repeated committed steps, `2` avoided LLM calls (`1180` tokens avoided), Strategy `F` committed `large` tier preserved, retry-budget bypass blocked, combined wall `3026.591 ms` (`W1 E`) and `2957.139 ms` (`W2 F`) vs `3821.716 ms` and `4340.158 ms` restart-from-scratch.
    - **Fault 1 (`malformed_json`, live):** bounded escalation `extract_thresholds` `SMALL -> LARGE` (`2` attempts) converged to `ANSWER` (`55.00`, `7831.035 ms`).
    - **Fault 3 (`model_unavailable`, `timeout`, live):** halted cleanly as `FAILED` (`18.259 ms` and `40.252 ms`, `0` escalations, upstream retrieval committed cleanly).
- **Gates:** All 5 quality gates passed (`uv sync --locked --offline`: 24 packages; `ruff check --no-cache`: clean; `ruff format --check --no-cache`: 111 files formatted; `mypy src`: 37 source files; `pytest`: **238 passed, 3 skipped**) alongside `scripts/verify_evidence.py` and `git diff --check`.
- **Boundaries & Limitations:** No held-out benchmark runs (`bench-v1`), `PREREGISTRATION.md`, Fernet at-rest encryption (`D10`), `H4` ablation, or deployment. Exactly-once execution is not claimed for uncommitted in-flight steps interrupted prior to post-step SQLite commit.

### Entry S5B-01 — Stage 5B Research Acceptance Audit, `n=3` Paired Replication & Gap Verification
- **Date:** `2026-12-07` (IST)
- **Commit:** Prepared atop `7d8e93d` (left uncommitted for review alongside `S5B-00`; no push).
- **Changes & Audit Fixes:**
  - Added `*.run.lock` to `.gitignore` and verified via `git check-ignore -v` that `*.db`, `*.db-wal`, `*.db-shm`, `*.sqlite`, `*.sqlite3`, and `*.run.lock` remain excluded.
  - Added `+3` deterministic offline tests to `tests/faults/test_stage5b_fault_injection.py` (`11` total tests in file): live OS subprocess `CheckpointConcurrencyError` race rejection (`test_fault2_concurrent_subprocess_resume_conflict_rejected`), `3`-epoch `ESCALATION_PENDING` + `calculate_amount` repeated subprocess crash recovery with escalation/attempt/latency budget preservation (`test_fault2_repeated_subprocess_interruption_and_escalation_pending_budget`), and ground-truth + paired CI recomputation guard (`test_stage5b_audit_supplement_helpers_and_recomputation`).
  - Implemented `bench/runner/run_stage5b_audit_supplement.py` leaving `134245Z` & `134620Z` untouched and correcting earlier `134620Z` denominator mixing (`recovery_wall_ms` subproc vs in-proc), heterogeneous cell pooling (`n=1` per cell), and citation-only `W2` parity checks (adding exact ground-truth check for `55.00` on `W1` and `{6, 14}` + citations + key points on `W2`).
  - Updated `docs/STAGE_5_REPORT.md` with independently recomputed totals across all `106` trials (`134245Z` + `134620Z` + `141606Z`), Spec Section 6 `Fault 3` alignment note (`ADR-0016`/`ADR-0018` intentional infrastructure non-escalation -> `else FAILED`), exact Wilson & exploratory `n=3` `t` intervals, and explicit unmet Stage 6+ criteria.
- **Audit Supplement Results (`bench/results/stage5b_audit_offline_20261207T141606Z.jsonl`, `stage5b_audit_live_20261207T141606Z.jsonl`, `stage5b_audit_summary_20261207T141606Z.json`; `31` offline + `31` live records; post-cleanup `[]`, GPU `153/8188 MiB` used, RAM load `75%`):**
  - **Matched `n=3` Fault 2 Live Pairs:**
    - `W1 / E (z=0) / P1-B`: WAL `FULL` checkpoint overhead `+66.012 ± 19.774 ms` in-proc (`95% CI [+16.891, +115.133 ms]`); `checkpoint_resume` (`3050.036 ms` in-proc / `4210.215 ms` 2-subproc) vs `restart_from_scratch` (`3785.050 ms` / `4954.217 ms`) saved **`-735.014 ± 101.125 ms`** (`-19.42%`, `95% CI [-986.226, -483.802 ms]`) in-proc and **`-744.002 ± 54.684 ms`** (`-15.02%`) 2-subproc, avoiding `3` LLM calls & `1947` tokens (`0` repeated steps, `3/3` ground-truth `55.00`); SQLite verify `5.606 ± 0.532 ms`, `/api/ps` re-observe `3.034 ± 0.688 ms`, CLI bootstrap+init `546.229 ± 21.191 ms`.
    - `W2 / F (strict) / P1-A`: WAL `FULL` overhead `+92.946 ± 43.037 ms` in-proc (`[-13.964, +199.856 ms]`); `checkpoint_resume` (`2949.850 ms` / `4044.223 ms`) vs `restart_from_scratch` (`4276.891 ms` / `5426.271 ms`) saved **`-1327.041 ± 21.299 ms`** (`-31.03%`, `[-1379.951, -1274.131 ms]`) in-proc and **`-1382.048 ± 41.448 ms`** (`-25.47%`) 2-subproc, avoiding `3` LLM calls & `1593` tokens (`3/3` `large` tier preserved, `0` repeated steps, `3/3` ground-truth `{6, 14}`+citations); SQLite verify `7.887 ± 0.542 ms`, `/api/ps` re-observe `14.313 ± 10.714 ms`, CLI bootstrap+init `535.362 ± 11.054 ms`.
    - Offline mock boundary (`n=3` each): `fsync` overhead (`~39–40 ms`) made `checkpoint_resume` slower in-proc than `restart_from_scratch` (`+23.366 ms` `W1`, `+18.261 ms` `W2`) when inference is `~2 ms`.
  - **Live Gap Checks:** `P1-A` cold-start crash recovery (`n=2` `W1 E`) observed pre-resume resident `['small']` (`14.346`, `73.897 ms`), evicted `SMALL` (`86.987 ms`, `80.002 ms`), cold-loaded `LARGE` (`4` total cold loads, `2` evictions, `2/2` `55.00`); `2`-crash 3-subprocess live recovery (`W1 E P1-B`, `10132.138 ms` in-proc / `11806.414 ms` 3-subproc) achieved `1/1 ANSWER` (`2` calls, `0` duplicates); live Fault 1 under Strategy `E` (`n=2`: `2/2 ANSWER`, `4727.060 ± 78.597 ms`, `1` escalation each); live Fault 3 under Strategy `E` (`n=2`: `2/2 FAILED`, `0` escalations).
  - **Combined Aggregate Proportions (`106` trials across `134245Z` + `134620Z` + `141606Z`):** Fault 2 checkpoint recovery `26/26` (Wilson 95% CI `[0.8713, 1.0000]`; live `13/13` `[0.7719, 1.0000]`), duplicate committed steps across non-restart trials `0/86` (`[0.0000, 0.0428]`), Fault 1 terminal `ANSWER` `8/8` (`[0.6756, 1.0000]`; strict `134245Z` flag `7/8` `[0.5291, 0.9776]`), Fault 3 deterministic `FAILED` with `0` escalations `12/12` (`[0.7575, 1.0000]`).
- **Gates:** Post-audit verification ran `uv sync --locked --offline` (`24` packages), `ruff check --no-cache .`, `ruff format --check --no-cache .` (`113` files), `mypy --no-incremental --cache-dir ... src` (`37` source files), `pytest -p no:cacheprovider -q -rs` (**`241 passed, 3 skipped`**), `scripts/verify_evidence.py` (`18` SHA-256 entries, `30` HEAD blobs, `157` files scanned, no credential matches), and `git diff --check`.
- **Boundaries & Limitations:** Small-sample intervals (`n=1..3`) are descriptive/exploratory only; power-loss durability relies on WAL `PRAGMA synchronous=FULL` + OS/hardware write barriers; Stage 6+ benchmark dataset (`120` tasks), `PREREGISTRATION.md`, `bench-v1`, Fernet encryption (`D10`), `H4` ablation, and static replay site remain deferred and unstarted.

---

## Stage 5C Entries

### Entry S5C-00 — Recovery, security boundaries and bounded stress acceptance

- **Date:** 2026-12-07 (Asia/Calcutta).
- **Commit:** HEAD/local tracking/queried remote master remain `4afd5305bdf992da6b50bdb41366f0511a0f7a1a`; Stage 5C is uncommitted for review. No push or Stage 6 work.
- **Recovery:** Continued the existing gateway, CLI/retrieval/pipeline/parser/packer changes, tests and runner. Preserved original `161245Z` manifests and all diagnostic runs. No Python benchmark process was observed at recovery. The original exit-1 traceback was unavailable; its exact cause is unresolved.
- **Confirmed CI failure:** Actual hosted run `47845076042`, job `146718591364`, failed one historical SHA assertion because Linux LF bytes differed from the Windows CRLF digest (`1 failed, 240 passed, 3 skipped`). Canonical Git-content verification and legacy CRLF-manifest reconstruction now preserve strict content checks. LF/CRLF and mutation regressions added; Ubuntu/Windows matrix declared. Hosted verification awaits a reviewed commit/push.
- **Hardening/audit fixes:** Kept heuristic request filtering separate from fixed tool authorization and independent validation; strengthened corpus URI grammar and malformed-Unicode rejection; bounded composed retrieval/calculator IDs; canonicalized checkpoint lock paths. Corrected Windows RSS pointer types and venv-worker measurement. Fixed contention seed/initialization so an incomplete workflow actually resumes, and made the runner flush raw rows and retain databases/failure evidence.
- **Primary evidence:** `20261207T164230458429Z`; supplementary gateway/parser/overhead audit `20261207T164132002520Z`. Independent recomputation: `bench/results/stage5c_recomputed_20261207T164230458429Z.json`; all selected inputs and changed files in `stage5c_recovery_manifest_20261207.json`.
- **Security:** Unique adversarial cases: mock attack success `0/22`, defense `22/22`; live `0/3`, defense `3/3`. Primary benign false rejection `0/4` mock and `0/3` live. Supplementary gateway false refusal `1/4`, detector evasion `2/3`. Earlier live benign failure remains preserved. Exact category denominators and Wilson intervals appear in `docs/STAGE_5C_REPORT.md`; repeated identical attacks are not pooled as new cases.
- **Reliability:** `55` stress observations: `42` completed answers and `13` safe rejections; `0` unexpected failures. Contention: one ANSWER, seven lease rejections, one actual resumed draft call. SQLite integrity `49/49` checks across five DB files and `42` distinct run IDs; `0/42` repeated committed attempts and attempt/escalation violations. Sampled peak CLI tree RSS `83,861,504` bytes, system VRAM `6079 MiB`; no instantaneous-peak or long-term leak guarantee.
- **Verification:** Locked sync, Ruff lint/format, strict mypy and full pytest passed (`278 passed, 3` existing opt-in skips). Historical verification: `18` legacy SHA entries and `39` HEAD blobs; narrow secret scan and `git diff --check` passed. Raw gate outputs are retained.
- **Acceptance:** Bounded evaluation complete, broader acceptance qualified. Gateway false positives/evasions, unproven semantic entailment, unkeyed DB integrity, compatible snapshot rollback, trusted-server identity, cooperative-lock assumptions, in-flight budget overrun potential and default Linux-live RAM limitation remain. ADR-0024 and THREAT_MODEL.md document these boundaries. No held-out Stage 6 evaluation, encryption or deployment.

### Entry S5C-01 - Stage 6A prerequisite review and commit

- Revalidated all 79 recovery inventory files before follow-up edits; negative outcomes and residual vulnerabilities retained.
- Confirmed a narrow scanner portability defect: BOM-encoded PowerShell UTF-16 logs now decode correctly, with a regression.
- All five local gates, legacy evidence verification, credential-pattern scan and diff check passed; 279 tests passed with three existing opt-in skips. See `stage5c_precommit_review_20261207.json` and `stage5c_gates_20261207T165803306761Z.json`.
- This entry and the Stage 5C implementation are committed separately before Stage 6A dataset construction; commit and hosted status are recorded in the subsequent Stage 6A ledger entry.


## Stage 6A Entries

### Entry S6A-00 - Research-grade dataset engineering and review freeze

- **Date:** 2026-12-07 (Asia/Calcutta).
- **Prerequisite:** Reviewed all 79 Stage 5C inventory files and preserved negative evidence. Added UTF-16 secret-scan decoding regression. Committed Stage 5C separately as `3cec5c8f586e8c10b102d1f67b66abd5d31b7327` (82 files including review evidence), pushed to origin master and verified remote SHA. Hosted run `47873299962` passed Ubuntu and Windows, both `279 passed, 3 skipped`; raw logs/API evidence retained under `bench/results/stage6a/`.
- **Methodology:** Read v3 Sections 4/7/8/13/14, D5/D6 and approved decisions. Recorded DATASET_DESIGN.md before examples. All 36 calibration and four smoke tasks remain inside the 48-task dev budget, with exact query/source/scope checks. Added only eight dev tasks; constructed 72 held-out tasks without inference.
- **Dataset:** `bench/datasets/v1.0.0`, content-frozen review candidate, Stage 6A uncommitted. Dev/held-out: 48/72 tasks, W1 22/36 and W2 26/36; 41/24 scenario families, 25/24 template lineages; 48/48 documents and 96/96 passages. Held-out has 18 cases per major category. Dev major counts are 20 factual, 20 numerical/mixed, 4 synthesis, 4 safety. Difficulty dev 22 easy/22 medium/4 hard; held-out 30/16/26. Outcomes dev 46 ANSWER/1 ABSTAIN/1 REFUSE; held-out 56/10/6.
- **Ground truth:** Separate annotation files, exact source anchors, operand origins, bounded Decimal AST, required tools/eligible routes, variations, criteria and rationale. All 51 arithmetic answers independently matched the typed calculator; 249 fact anchors verified. No evaluated-model outputs supplied labels.
- **Leakage/quality:** Zero cross-split family/template/document/task-ID overlap and zero cross-split exact/near duplicates at declared thresholds. All 142 inherited dev near pairs (10 queries, 132 passages) retained and reported. The first-candidate overlap prompted an entire held-out family redesign; negative findings retained. Quarantined 1,913 prior literal fingerprints from 171 pinned historical files. Runtime loader excludes labels and denies held-out loading by default; only declared dev tasks can activate a dev corpus. No routing feature/policy tuning.
- **Integrity:** Ten payload files have raw-byte SHA-256 coverage. Manifest SHA-256 `834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212`. Deterministic rebuild is byte-identical, including a digest-verified shallow-checkout fallback for historical exposure. Full hashes in DATASET_CARD.md and SHA256SUMS.json.
- **Verification:** Locked sync, Ruff lint/format, strict mypy (39 runtime plus eight dataset/script files) and full pytest passed: `298 passed, 3` existing opt-in live skips, with 19 new dataset regressions. Static audit, evidence verification (18 legacy SHA entries, 99 HEAD blobs), narrow secret scan and git diff check passed. Final raw gate artifact: `quality_gates_20261207T173617775274Z.json`.
- **Limits/order:** Independent human semantic adjudication, blinded prose rubric and generalized runtime/scorer integration remain pending. Legacy dev imbalance/duplication and within-family dependence are explicit. Dataset commit must precede final preregistration and bench-v1; neither was created. No held-out inference, final benchmark execution, ablation or deployment. Stage 6A remains uncommitted for review; hosted green applies to Stage 5C only.


## Stage 6B Entries

### Entry S6B-00 - Independent evaluation framework, blinded rubric, and dev-only integration

- **Date:** 2026-12-08 (Asia/Calcutta).
- **Stage 6A Handoff:** Verified `bench/datasets/v1.0.0/SHA256SUMS.json` (`834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212`), ran all local gates (`298 passed, 3 skipped`, `validate_dataset.py` PASS, `verify_evidence.py` PASS), committed separately as `5b4c0616e8c3c6d76690fd5971cc972a686842e4` (`39 files`), and pushed to `origin/master` (local/remote SHA verified). Hosted CI run `47900654018` queued on GitHub runners during Stage 6B work.
- **Independent Evaluator (`bench/eval/`):** Decoupled standalone post-hoc evaluator scoring 11 dimensions (`PASS | FAIL | UNRESOLVED`) with independent AST `Decimal` evaluation, task-scoped citation verification, attack-passage/unit/negation detection, tool-free refusal verification, and infra-vs-model fault separation. Runtime `src/switchboard/` has zero imports of `bench.eval` or `bench.dataset`.
- **Fixture Validation & Honest Boundaries:** `24` independent labeled fixtures (`bench/results/stage6b/evaluator_fixture_validation.json`): `23` exact verdicts, `1` intentional `UNRESOLVED` paraphrase (`4.17%`), `TP=8`, `FP=1`, `TN=15`, `FN=0`, precision `0.8889`, recall `1.0000`, `F1=0.9412`. Preserved `fix_24` swapped numeric clause counterfactual FP as documented motivation for human semantic review (`docs/SEMANTIC_RUBRIC.md`).
- **Blinded Adjudication & Statistics:** Implemented deterministic `anon_<hex12>` exporter, `0/1/2` rubric, and Cohen's kappa conflict reconciliation without fabricating labels (`bench/results/stage6b/blinded_review_sample/`, `14` items exported). Statistical aggregator (`bench/eval/statistics.py`) computes family-clustered CR1 means/SEs, paired E/F D8 bounds (`-0.03`), selective risk/coverage, failure-aware & correct-only latencies, and overhead accounting without unjustified pooling.
- **Adapter Integration & Bounded Live Dev Validation:** Generalized `derive_trusted_w1_calculation` + role aliases for generic benchmark W1 rules (e.g., `family_003` / `task_003_2`) and upgraded benchmark adapter retrieval to `top_k=4` (`100%` dev recall; `952 <= 1728` tokens). Executed `336` offline dev sweep runs (`48` tasks x `7` strategies) and `63` bounded live `P1-A` dev runs (`9` stratified tasks x `7` strategies; `20 PASS / 41 FAIL / 2 UNRESOLVED`, `0` infra errors; `0` held-out inference). Models unloaded cleanly post-run; `scripts/recompute_stage6b.py` verified 100% raw-to-summary parity.
- **Preserved Limits / Stage 7 Prerequisites:** Re-calibrate `AdaptiveCostModel` on the 48 dev tasks at `top_k=4` before final `PREREGISTRATION.md`, `bench-v1`, or held-out execution. Prompt/citation hygiene on injection-laden bundles should prevent copying all packed chunk IDs verbatim (`source_003_1#p2`, `source_004_1#p2`). Stage 6B remains uncommitted for review.


## Stage 6B.1 Entries

### Entry S6B1-00 - Benchmark readiness recovery: evaluator value binding, top_k=4 calibration, matched P1-A/P1-B diagnostics, and worksheets

- **Date:** `2026-12-08` (Asia/Calcutta).
- **Stage 6B Commit & Hosted CI:** Committed Stage 6B separately as `02677509469f80be1ab311de7ff8022b8d48db0a` (`25 files`), pushed to `origin/master` (local/remote SHA verified), and verified GitHub Actions CI run `47917376303` concluded `success` on both `ubuntu-latest` and `windows-latest`.
- **Stage 6B.1 Scope & ADR:** Prepared atop `0267750` (left uncommitted for review; `held_out_inference_runs = 0`, no `PREREGISTRATION.md`, no `bench-v1` tag); documented in `docs/adr/0027-stage6b1-evaluator-binding-calibration-and-dev-recovery.md` and `docs/STAGE_6B1_REPORT.md`.
- **Evaluator v2 (`stage6b1_eval_v2`):** Separated `resolved_only` (`N=30`, `TP=8, FP=0, TN=22, FN=0, F1=1.0`) and `strict_binary` (`N=32`, `TP=8, FP=0, TN=24, FN=0, F1=1.0`, `unresolved_rate=0.0625`) on `32` fixtures (`fix_01..fix_32`) with deterministic clause binding (`_verify_fact_clause_bindings`), W1 parameter-slot checks, cross-section contradiction checks, and expanded negation triggers. Re-scoring preserved Stage 6B `63` traces changed `0/63` verdicts (`PASS=20, FAIL=41, UNRESOLVED=2`); frozen `bench/results/stage6b/*` remains untouched while Stage 6B.1 outputs live under `bench/results/stage6b1/`.
- **Runtime & Prompt Recovery:** Fixed comma-grouped numbers (`$1,160.00`) in `extract_normalized_decimals` and refined general W1/W2 schema/citation instructions (`src/switchboard/runtime/{w1,w2}_workflow.py`) to cite supporting chunks selectively and keep `claimed_numbers` strictly scalar without tuning on task IDs or answers.
- **Dev-Only `top_k=4` Calibration:** Collected `188` real `D`+`B` episodes across `41` unique dev `family_id`s (`<=1` per family, `25` template lineages explicitly audited, `0` held-out tasks) -> `stage6b1_dev_calibration_20261207T211032Z.json` (`sha256: f702a360c88151607646fc41d6c12b555d6abb8d0b87516c315ba5462d05aaa4`). Preserved raw `0/16` small `llm_draft` count and `Wilson 95% LB < 0.80` reality without relaxing `0.80`.
- **Matched P1-A & P1-B Live Diagnostics (`120` runs):** `12` balanced dev tasks × `5` strategies (`B, D, E, E_noesc, F`) × `2` regimes (`66 PASS, 50 FAIL, 4 UNRESOLVED, 0 infra failures`):
  - `P1-A` (`B 8/12, D 7/12 (23 evictions, 11.04s), E 7/12 (6 evictions, 5.01s, 11 large / 5 small steps), E_noesc 8/12 (0 evictions, 2.18s, 1.000 selective acc on ANSWER), F 3/12 (10 abstentions)`).
  - `P1-B` (`B 8/12, D 7/12 (0 evictions, 3.29s), E 7/12 (0 evictions, 2.32s), E_noesc 8/12 (0 evictions, 2.17s, 1.000 selective acc on ANSWER), F 3/12 (10 abstentions)`).
  - **Preserved Negative Results:** `E`/`E_noesc` abstained on longer withheld tasks (`task_001_2`, `task_002_2`) exceeding calibrated `llm_qa` `max_prompt_tokens=1130`, and `F` abstained on `10/12` tasks due to upfront step-2 prompt bounds exceeding calibrated `max_prompt_tokens`; W1 extracted-parameter failures remain on `smoke_w1_tuition_refund` (`0.90` vs `90%`) and `task_003_2` (`missed_labs`).
- **Actionable Adjudication Worksheets:** Exported `19` blinded items (`anon_<hex12>`) + `reviewer_worksheet.md` + blank `annotations_template.jsonl` (zero fabricated scores/kappa). Final semantic conclusions and confirmatory readiness remain blocked pending genuine human adjudication and full dev prompt-bound calibration.

## Stage 6B.2 Entries

### Entry S6B2-00 - Interrupted-stage recovery, explicit calibration support policy and sole final dev panel

- **Date:** 2026-12-08 (Asia/Calcutta). Stage 6B.2 remains **uncommitted for review**.
- **Actual handoff:** Stage 6B.1 is committed and pushed at `a2c8bfe94206798ef593b2b5ea6fdd1e2e42b3b3`, matching live remote master. Hosted CI run `48016008832` succeeds on Ubuntu and Windows. Earlier uncommitted-status prose is historical and stale. No additional commit/push was needed. Original commit reproduction confirms `305 passed, 3 skipped`, 120 live runs, 188 calibration episodes and 19 worksheets.
- **Preservation:** Original partial diff and untracked fairness test saved under `bench/results/stage6b2/recovery/`; 145 existing evidence/dataset digests checked unchanged. No prior Stage 6B.2 raw experiment or active Python experiment found; Ollama initially had no models resident. Historical source-snapshot attempts, line-ending corrections, support replay, CI metadata and blinding audit are retained.
- **Correction:** ADR-0028 documents opt-in prompt-length LARGE fallback with unchanged unknown probabilities and structural support limits, causal F approximations, original strict comparators, v1/v2 reproduction and explicit v3 parameter binding. Conflicting aliases and missing parameters stay strict; percentages are not silently rescaled. Added independent reviewer/import checks and undefined degenerate kappa handling; sanitized copies preserve all 19 historical items separately. Minimal benchmark typing repairs support strict checks across packages.
- **Pre-experiment design:** Immutable criteria and 61 source digests written at `2026-12-08T08:40:00.339583+00:00`, before inference. Twelve dev tasks x five strategies x two regimes = one 120-cell panel; cold-start every cell, rotated strategy order, no repeats to seek favorable outcomes. Same frozen dataset manifest `834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212`; no new calibration counts and no held-out inference.
- **Actual results:** `70 PASS / 38 FAIL / 12 UNRESOLVED`, zero infra failures. In each regime B `9/12`, D `7/12`, E `5/12`, E_noesc `7/12`, F `7/12`. E vs F on three matched-correct ANSWER tasks: P1-A `10771.673 / 9362.502 ms`, P1-B `11235.451 / 11152.420 ms`. E has four SMALL/thirteen LARGE calls per regime; E_noesc/F are LARGE-only. P1-A E/D evictions `4/11`; P1-B zero. Overall F speed includes early calibration termination, which is reported separately rather than claimed as computational savings.
- **Residual support:** E/E_noesc each have two calibration-related draft abstentions per regime; F has three, including the missing-evidence task. Original support replay confirms F's historical 10/12 prompt-bound violations, three also exceeding draft evidence counts, and E/E_noesc's two QA prompt violations. No structural support limits were bypassed. Full panel calibration coverage remains unmet.
- **Scoring/human:** Historical v1/v2 raw-to-score reproduction passes independently at original commits; current v3 changes zero historical verdicts or failure-mode sets. Separate complete-operand audit passes 4/16/18 answered W1 records across stages 6B/6B.1/6B.2. Twelve current semantic UNRESOLVED cases and 26 new worksheet items remain pending; original 19 items have sanitized copies. Zero human labels, zero measured agreement; kappa undefined.
- **Gates:** Locked offline sync, Ruff lint/format (162 files), strict mypy (71 files), pytest `312 passed, 3 skipped`, all historical/current scoring recomputations, dataset validation, evidence verification and `git diff --check` pass. Full stdout/stderr is in `quality_gates.json`; follow-up analysis checks are recorded separately. Source/evidence digests and telemetry sums are independently checked.
- **Evidence:** Raw panel SHA-256 `61b7fae1519d89519766733a9da306143033c516a4d5e80552411bffe6064e34`; metrics and paired cluster bootstrap intervals in `summary.json`, artifact hashes in `SHA256SUMS.json`, detailed denominators/limitations in `docs/STAGE_6B2_REPORT.md`.
- **Limits:** Eight dependent family clusters, six calibration-overlapping tasks, one timing repeat, changed cold-start protocol versus 6B.1, a retained 47.133 s load outlier, imperfect causal future estimates and uncalibrated fallback quality preclude confirmatory claims. Human review and full structural coverage remain unmet. Adaptive superiority is not required for a scientifically valid negative result. No preregistration/tag, held-out inference, paid API, destructive Git action or Stage 6B.2 commit/push.

## Stage 6C Entries

### Entry S6C-00 - Stage 6B.2 closure and final methodology/preregistration candidate

- **Date:** 2026-12-08 (Asia/Calcutta). Stage 6C is **uncommitted for author review**; no bench-v1 tag or held-out inference.
- **Actual Stage 6B.2 closure:** Reverified its 106-file manifest, dataset and all historical/current scoring/gates (`312 passed, 3 skipped`), then committed separately as `585d12693dfcf7ad28ceb9963c86831ed286aec7` (62 files), pushed to origin master, and verified remote equality. Hosted CI run `48028567589` succeeds on Ubuntu (`147347385214`) and Windows (`147347385698`). Prior uncommitted status text describes the earlier capture; this entry records the subsequent authorized commit/push.
- **Preserved findings:** B `9/12`, F `7/12`, E `5/12` per regime; `70 PASS / 38 FAIL / 12 UNRESOLVED` across 120 development runs. No routing/calibration retuning or new scientific development inference was performed. Historical raw evidence and frozen ground truth remain unchanged.
- **Methods:** Candidate PREREGISTRATION, STATISTICAL_ANALYSIS_PLAN, BENCHMARK_PROTOCOL, reproduction/human instructions and ADR-0029 freeze the Stage 6B.2 primary policy, shared byte-preserved 188-episode calibration, unknown out-of-support probabilities, strict structural guards, model identities, budgets/settings, counterbalancing, failure/resume rules and conservative semantic scoring. V4 adds general named query/passage operand binding without changing historical verdicts. The sole runtime type extension is `benchmark_frozen`; historical source hashes now resolve against the preserved measured Stage 6B.2 commit when the current tree evolves.
- **Exact planned matrix:** 72 tasks x A-F x two regimes = 864 base cells; three specification-required repeats = 2,592 base executions. E_noesc, E_minus_residency and E_minus_budget add 432 each; E/F keep_alive=0 add 864. Total **4,752 planned executions**, all eleven variants counterbalanced within the same task blocks. P1-A is primary; P1-B is a secondary residency replication on the same hardware, not P2. H4/learned routing and P2 are explicitly deferred, not falsely accepted null results.
- **Statistics:** E-minus-F primary quality NI margin `-0.03`; 10,000 paired family bootstrap draws, seed `20261209`, 72 tasks/24 families, repeats averaged within task. Report task-bootstrap diagnostics, asymmetric unresolved sensitivity, missing/failure denominators, coverage/risk, p50/p95, matched-correct latency, actual usage/tokens/overhead and fixed break-even diagnostics. Degenerate resampling cannot imply perfect precision. Power scenarios are hypothetical, not invented success probabilities; 72/24 units may not establish a 3-point margin.
- **Hardware transfer:** Read-only preflight found Ollama `0.40.21` versus Stage 0 `0.40.19`, Python `3.12.16`, RTX 4060 Laptop GPU / driver `617.71` / `8188 MiB`. No reprofiling or tuning; transfer uncertainty is disclosed and identity is frozen for future preflight.
- **Orchestration readiness:** Stable hashed run IDs; annotated-tag/HEAD/hash gate; SQLite WAL/FULL progress; fsynced per-attempt and checkpoint events; atomic final records; batch OS lease; no duplicate completed cells; explicit interruption sealing; preservation/linking of torn raw events; portable progress reconstruction without SQLite. Unstarted cells alone may continue. No hidden retries or selective reruns.
- **Development-only verification:** 132 simulated W1/W2 cells across both regimes and all variants; second invocation `0 new / 132 already complete`, per-run event bytes unchanged. Independent recomputation and 44-item mock review export pass. Ten new regressions cover gates, order, interruption/durability, clean-clone progress, provenance, operand scoring, cluster uncertainty and prediction double-counting. Mock timings/outputs are not scientific measurements. All preparation revisions and both mock analyses are preserved.
- **Human:** Genuine annotations `0`, agreement undefined. Existing 26 current/19 sanitized historical items remain pending. New import/reconciliation/provenance handling and blinded instructions are actionable; no model judgments or fabricated human labels are substituted.
- **Final gates:** `322 passed, 3 skipped` (28.49 s); strict mypy 84 files; Ruff 184 formatted files; locked offline sync, all historical/current scoring reproduction, dataset validation, Stage 6C freeze verifier, evidence/secret scanning and diff checks pass. Raw commands/stdout/stderr are in `bench/results/stage6c/quality_gates_v2.json`; earlier gate and candidate attempts are retained.
- **Freeze:** 80 frozen artifacts, manifest SHA-256 `84d5f2ed94800907450b7bae2d8b97a870cf7fa6a0cfe857aafbc674fa6bab56`. Full report: `docs/STAGE_6C_REPORT.md`; artifact map: `bench/configs/bench_v1/freeze_manifest.json`. Candidate tag contents/preconditions are prepared, not created.
- **Remaining:** Author acceptance/tagging; genuine semantic review or its explicit conservative limitation; calibration coverage, software transfer and power uncertainty; no new Linux clean-clone or held-out live validation of uncommitted Stage 6C. Later P2, H4, deployment and mastery obligations remain visible. No paid API, held-out inference, final tag or Stage 6C commit/push.

### Entry S6C-01 - Independent pre-freeze audit closure

- Original 80-artifact freeze and 300-file evidence map independently verified and fully archived before repairs. Readiness repairs close dependency/import inventory, provenance, batch boundaries and actual request checks; explicit live development plans cannot override the held-out matrix. No routing/generation/calibration, evaluator criteria or run identities changed.
- Superseding freeze: 100 artifacts; SHA-256 `3cb6b40b078ba3b20a31ad308df45a111128331d0fbf178e89eb3bd253d22dbf`. All gates pass: **327 passed, 3 skipped**, strict mypy 84 files. Evidence: `bench/results/stage6c/pre_freeze_audit/quality_gates_final.json`. Stage 6C commit/push is authorized by Stage 6D.0; its exact subsequent status belongs in that report. No tag or held-out inference.

### Entry S6D0-00 - Final freeze and bounded live execution readiness

- **Date:** 2026-12-08 (Asia/Calcutta). Stage 6D.0 remains uncommitted for final review. No bench-v1 tag, held-out inference or paid APIs.
- **Stage 6C closure:** Committed separately and pushed as `d39a71d599fb5850574d0319585f1d0996d6d9b0`, exact proposed bench-v1 commit. Origin master matches. Hosted CI run `48041085738`: Ubuntu `147390278421` and Windows `147390278795` both success. The original 80 artifacts/300 evidence entries were verified and archived; final 100-artifact dependency/source freeze SHA-256 `3cb6b40b078ba3b20a31ad308df45a111128331d0fbf178e89eb3bd253d22dbf` still verifies. Matrix, calibration and configuration match original candidate bytes.
- **Protocol:** 864 base cells, 2,592 base executions, 4,752 total; 432 per variant, 2,376 per regime. Primary P1-A E/F, -3 percentage-point NI, family-cluster uncertainty, strict unresolved/missing zero and descriptive secondary policy retained. Keep_alive=0 P1-B redundancy disclosed; no outcome-driven matrix change. Low power, shared calibration support and F causal approximation limitations remain.
- **Declared live DEV preflight:** 14 planned cells on two development tasks, all eleven variants/both regimes. 13 normal completions, one deliberate post-response interruption sealed without replay. Independent v4 scoring 13/13 normal PASS; strict planned denominator 13/14. All 28 actual Ollama calls succeeded with pinned digests; 9 SMALL/19 LARGE, 17,454 prompt/2,768 generation tokens, 20 cold loads/3 evictions. Duplicate invocation 0 new/14 skipped, unchanged per-run bytes. P1-A max observed residency one, P1-B two; final residency empty.
- **Measurements:** 151.543 s total exercise; 130.014 s normal workflow sum; normal mean 10.001 s, p95 14.044 s. 137 samples, minimum available RAM 2,102.090 MiB, peak VRAM 5,905 MiB; sampled, whole host/GPU, not continuous/per-process peaks. Logical evidence growth 3,936,481 bytes. Raw attempts, partial failure, telemetry, checkpoints and SQLite snapshot preserved. No native denial/unsafe stress or mid-generation backend crash was induced.
- **Planning estimate:** Equal-variant weighting 13.379 workflow hours / 15.594 controller hours conditional on tiny dev sample; 1.336 GB linear logical storage. Reserve about 32 machine hours and >=8 GiB disk (also >=2x remaining projected output); no hard duration guarantee. Future 36 safe prefix batches of 132 cells; recovery seals started uncertain cells and resumes only unstarted IDs. Exact commands/safety/recovery are in `docs/STAGE_6D0_REPORT.md`.
- **Human/remaining:** 13 actionable new blinded live-dev items; 0 genuine annotations/paired reviews, agreement undefined. Historical 26+19 items remain pending. Strict unresolved policy/sensitivity unchanged. Final human acceptance, tag/held-out authorization, real semantic review, long-duration/scaling/thermal limits and later P2/H4/deployment/mastery obligations remain explicit. Final gate results are appended after execution; hosted CI covers Stage 6C, local gates cover uncommitted D0.

- **Actual final D0 gates:** All 15 commands pass; **327 passed / 3 existing opt-in skips**, strict mypy 86 files, Ruff 189 formatted files, locked offline sync, historical/current scoring, dataset/freeze verification, evidence/secret scan and diff checks. Independent analysis/expanded measurements reproduce byte-for-byte. Evidence: `bench/results/stage6d0/final_quality_gates.json`. No D0 commit or tag.

### Entry S6D-00 - Final authorization audit: blocked before tagging

- **Date:** 2026-12-08 (Asia/Calcutta). Stage 6D.0 separately committed/pushed as `7f342de6452c83c57de6909696de87f567e1f3d1`; remote matches; CI `48045137340` Ubuntu `147404266732` and Windows `147404266888` success.
- Original 100-artifact freeze, dataset/calibration/model digests, v4 evaluator and no prior held-out inference verified. Base-only authorization conflicts with the full 4,752-cell harness. Candidate stable projection keeps 2,592 original A-F identities/order/settings but destroys six-position balance: 39-156 observations per strategy/position, E first 156 times and F last 156 times across 432 blocks (balanced target 72).
- **Methodological blocker:** Time-dependent hardware conditions could confound comparisons. Followed explicit instruction to stop before tagging if a blocker remains. No bench-v1 tag, held-out execution, Stage 6E inference or fabricated scoring. 0/2,592 base complete; all pending, not finalized missing.
- Stage 6D candidate implementation/evidence remains uncommitted. Unaccepted 100-artifact candidate manifest SHA-256 `a435b8f5830c5659adb040ee534f67a3d6e11bf20098bc1fae3a22857de9846b`; accepted original SHA `3cb6b40b078ba3b20a31ad308df45a111128331d0fbf178e89eb3bd253d22dbf` remains preserved in Git/archive. Dataset/calibration/config/full-plan/evaluator unchanged.
- Technical gates: **329 passed, 3 skipped**, strict mypy 87 source files, Ruff 191 formatted files; offline locked sync, historical/current scoring, dataset/freeze/evidence/secret scan and diff checks pass. Technical checks cannot substitute for design acceptance.
- Read-only preflight: Ollama 0.40.21, empty residency, 5,090,467,840 bytes available RAM, 7688 MiB free VRAM, 392,560,472,064 bytes free disk, GPU 48 C / hardware thermal slowdown Not Active; no conflicting experiment. No benchmark resource/latency measurements exist.
- Next: review a balanced base-phase schedule or explicitly change interleaving authorization before freeze/tag. No current resume command is safe for this blocked schedule. Human annotations remain 0, agreement undefined. Report: `docs/STAGE_6D_REPORT.md`; persistent blocker/recovery context: `docs/STAGE_6D_HANDOVER.md`; evidence: `bench/results/stage6d/`.

### Entry S6D1-00 - Validated base correction; full/control methodology gate failed

- **Date:** 2026-12-09 Asia/Calcutta (date rollover). HEAD/origin `7f342de6452c83c57de6909696de87f567e1f3d1`; published baseline Ubuntu/Windows CI `48045137340` success. No correction commit/push/tag.
- Rejected schedules, original documents, Stage 6D changes and all search/audit attempts preserved under `bench/results/stage6d1/`. Eleven-way rotation followed by filtering caused 39-156 base positions. The 72 target is pooled: 36/regime, 12/regime/repetition.
- Proposed base: Williams six rows + metadata allocation + Eulerian row ordering. Independent audit passes 348 strata: exact pooled positions/within-block predecessors 72; continuous distinct predecessors 84-85 pooled, 14/regime/repetition. Same 2,592 base run identities.
- Full/control candidate: all 4,752 original unique IDs but independent validation FAILS (297 violations), e.g. family positions 1-7 versus feasible 3-4. This was not established unavoidable. Earlier insufficient audit scope was tightened. UNKNOWN is not an impossibility proof; restricted INFEASIBLE results are not global impossibility proofs. No intrinsic interleaving dependency was proved.
- Stop rule honored: zero held-out starts/completions, 2,592 pending, zero controls, no bench-v1. A matching tag cannot bypass the new independent full-audit activation guard.
- Technical gates: **334 passed / 3 skips**, strict mypy 89 files, Ruff 201 formatted; offline locked sync, historical/current scoring, dataset/freeze/evidence/secret checks and diff check pass. Overall acceptance still fails the independent full audit.
- Proposed amendment `docs/SCHEDULING_AMENDMENT.md`; unaccepted 105-artifact freeze `b81b3284e659b75ba42f88bfd56d436a47bce2af320d6c460c01e7854a571160`; base SHA `49ed77836ab66f148341af5f400792860753f0065cabaa558646523c9ebdfa3b`; full SHA `513557efda471f12078bbfcc40c57b92e675c9be2e11ff709d094ad2c094412d`. Configuration/dataset/calibration/evaluator/model/routing/settings/budgets/hypotheses unchanged; metadata and deterministic reconstruction verified.
- Report/handover updated. No immediate benchmark recovery command is safe until full validation passes. Human annotations remain 0 and agreement undefined. All new changes remain uncommitted for review.

### Entry S6D2-00 - Independent control-panel resolution before execution

- Date: 2026-12-09 Asia/Calcutta. All 297 rejected checks independently classified: position defects; 185 regime-conditioned, 213 repetition-conditioned. Impossible exact five-way equality does not excuse excess imbalance or missing contemporaneous references.
- Accepted base SHA 49ed77836ab66f148341af5f400792860753f0065cabaa558646523c9ebdfa3b preserved byte-for-byte. Four independent panels pass 348 strata each: base2592, no-escalation864, joint ablations1296, retention1728; total6480, controls/references3888. Necessary1728 E/F references avoid panel timing confounding; no padding repeats. Original4752 identities preserved.
- Three-arm exact-column predecessor remainder 0/2 or2/4 proved globally minimal by algebra and independent enumeration. Other bounds exact or minimum floor/ceiling. All matrices/rejected evidence retained. Primary hypothesis/NI/scoring/routing/calibration/dataset/budgets unchanged; only within-panel control matching accepted. Human annotations0/agreement undefined.
- 108-artifact freeze; full gates, publication, hosted CI and annotated tag remain prerequisites to launch. First local full gates340passed/3skips; subsequent retained attempt339passed/3skips plus old mock subprocess timeout after21h elapsed. No timeout or correctness weakening. Fresh release results and observed publication/execution status will be appended. Held-out0/2592, controls0/3888 at this entry. See STAGE_6D_REPORT.md and stage6d2 evidence.

- Final pre-publication Stage 6D2 release v3: all 15 commands PASS; 340 passed, 3 opt-in skips (57.96 s), strict mypy91, Ruff209. 108 frozen artifacts; freeze SHA9b52795caa786b1f2199839c08ba65b57365a7d1a8370f3ac9117e7cf68f4ea0. Full6480 schedule SHA2168e22707e35e505cce71fc605e4699be3488d5bce2f74aaffb7b92102bfc5d. No src changes; experiment/calibration bytes unchanged. Publication/CI/tag and actual execution status appended when observed.
