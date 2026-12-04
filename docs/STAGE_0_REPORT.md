# Switchboard v3 — Stage 0 Report (`STAGE_0_REPORT.md`)

**Date:** 2026-12-04 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf)  
**Spec SHA-256:** `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`  
**Status:** Stage 0 audit complete. **Stopped pending user approval** for D1–D12 decisions, model pulls, `uv` installation, and Git initialization.

---

## 1. Workspace Status
- Project root checked: `C:\switchboard` and `C:\switchboard\specs`.
- Existing files before Stage 0: only `C:\switchboard\specs\Switchboard_v3_Build_Spec.pdf` (`113,488` bytes).
- Git repository status: **does not exist** (`fatal: not a git repository` in both `C:\switchboard` and `C:\switchboard\specs`).
- Original specification file preserved unchanged.

## 2. Specification Hash
- `SHA256`: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`

## 3. Hardware Findings (Measured)
Full details and commands are recorded in [HARDWARE.md](file:///C:/switchboard/docs/HARDWARE.md) and [LEDGER.md](file:///C:/switchboard/docs/LEDGER.md).

- **OS:** Windows 11 (`Windows-11-10.0.26200-SP0 AMD64`, 64-bit, DisplayVersion `25H2`, Build `26200`).
- **CPU:** `Intel(R) Core(TM) i7-14650HX`, `16` physical cores, `24` logical processors.
- **RAM:** `15.73 GiB` (`16,890,322,944` B) installed; **`3.39–3.42 GiB` (`78%` load) currently available** at audit time.
- **GPU:** `NVIDIA GeForce RTX 4060 Laptop GPU`, `8188 MiB` dedicated VRAM (`383–506 MiB` used / `7452–7575 MiB` free at idle, `0%` utilization, `50W` cap, `47°C`).
- **Driver / CUDA:** NVIDIA Driver `560.94`, CUDA `12.6` (`WDDM`).
- **Disk (`C:\`):** `951.65 GiB` total, `371.12 GiB` (`398,485,667,840` B) free.

## 4. Software Environment (Measured)
- **Python:** `3.13.3` (`C:\Users\tarma\AppData\Local\Programs\Python\Python313\python.exe`).
- **Git:** `2.53.0.windows.1`.
- **uv:** **Not installed** (absent from `PATH`, pip, `~/.local/bin`, `~/.cargo/bin`).
- **Ollama:** CLI & daemon `0.40.19`, reachable at `http://127.0.0.1:11434` (requires unsandboxed socket access from agent commands).

## 5. Installed Local Models (Measured)
- `qwen3:4b-instruct-2507-q4_K_M` (`digest: 0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`, `2.5 GB` / `2,497,293,803` B, `4.0B`, `Q4_K_M`, `gguf`/`ggml`, `context_length: 262144`, capabilities `["tools","thinking","completion"]`).
- Resident in `/api/ps`: none (`[]`) before and after smoke test.

## 6. Actual Smoke-Test Results (Measured)
Executed on `qwen3:4b-instruct-2507-q4_K_M` with `num_ctx=2048`, `num_predict=32`, `temperature=0.0`, `seed=42`, then unloaded with `keep_alive=0`:
- **Cold request:** Wall `6.3289 s`, `total_duration=6292.48 ms`, **`load_duration=6202.78 ms`**, `prompt_eval=16 tok / 45.69 ms`, `eval=2 tok / 20.76 ms`, response `"READY"`. `/api/ps`: `size = size_vram = 2,876,160,081 B` (`100%` GPU). GPU VRAM used `383 -> 3237 MiB` (`+2854 MiB`, leaving `4721 MiB` free). Host available RAM `3.390 -> 2.626 GiB`.
- **Warm request:** Wall `0.0589 s` (**107x faster than cold**), `total_duration=53.36 ms`, `load_duration=16.81 ms`, `prompt_eval=16 tok / 15.76 ms`, `eval=2 tok / 12.74 ms`, response `"READY"`.
- **Post-unload:** `/api/ps` empty (`[]`), VRAM restored to `383 MiB` used / `7575 MiB` free, host available RAM `3.211 GiB`.
- **Unmeasured (`TBD`):** Steady-state decode/prefill rates over longer outputs (128+ tokens) and larger context windows (`4096`), and all measurements on candidate small/large pairs.

## 7. Recommended Candidate Model Pairs (All Memory/Load Figures Beyond `qwen3:4b` Are Estimates)

| Pair | Small Tier | Large Tier | Est. Disk / Est. Peak VRAM (`num_ctx=2048–4096`) | Why Appropriate & Limitations |
|---|---|---|---|---|
| **Pair 1 (Recommended)** | `qwen2.5:1.5b-instruct-q4_K_M` *(or `3b`)* | `qwen2.5:7b-instruct-q4_K_M` | Small: ~1.0–2.0 GB / ~1.5–2.9 GiB **[EST.]**<br>Large: ~4.7 GB / ~5.3–6.0 GiB **[EST.]** | Same family & prompt format; sharp capability gap on W1/W2 JSON + synthesis; combined size exceeds 8 GiB VRAM, cleanly forcing eviction swaps; no thinking-token variance. **Limitation:** `7B` CPU-only Profile P2 requires freeing host RAM to `>=7–8 GiB`. |
| **Pair 2a (Zero/Low-RAM Fallback)** | `qwen3:1.7b` (Q4_K_M) | `qwen3:4b-instruct-2507-q4_K_M` *(installed)* | Small: ~1.1–1.4 GB / ~1.5–2.0 GiB **[EST.]**<br>Large: `2.5 GB` / `2.68 GiB` *(at `num_ctx=2048`)* **[MEASURED]** | Reuses installed `4B` model; fits even tight CPU-only RAM (~4.5 GiB). **Limitations:** Both fit in 8 GiB VRAM simultaneously unless `OLLAMA_MAX_LOADED_MODELS=1` is forced; narrower capability gap; `qwen3:1.7b` thinking mode must be disabled/controlled. |
| **Pair 2b (Qwen3 Full)** | `qwen3:4b-instruct-2507-q4_K_M` *(installed)* | `qwen3:8b` (Q4_K_M) | Small: `2.5 GB` / `2.68 GiB` **[MEASURED]**<br>Large: ~5.0–5.2 GB / ~5.7–6.5 GiB **[EST.]** | Reuses installed `4B` as small tier; forces VRAM swap cleanly. **Limitations:** `4B` may already succeed on too many W1/W2 steps (reducing routing contrast vs `1.5B–3B`); `8B` thinking tokens & CPU-only RAM pressure (`>=8 GiB` free needed). |
| **Pair 3 (Llama Alternative)** | `llama3.2:3b-instruct-q4_K_M` *(or `1b`)* | `llama3.1:8b-instruct-q4_K_M` | Small: ~2.0 GB / ~2.5–3.0 GiB **[EST.]**<br>Large: ~4.7–4.9 GB / ~5.5–6.3 GiB **[EST.]** | Widely cited literature baseline without thinking-token confounding. **Limitations:** Requires ~6.8 GB download; `8B` has same CPU-only RAM constraint (`>=8 GiB` free needed). |

*(Exact Ollama tags and digests must be verified against the Ollama registry before pulling upon user approval.)*

## 8. Proposed Controlled Profiling Protocol

### Telemetry Fields, Units & Observed Limitations
- `total_duration` (`ns`): Server-side total request time. Excludes client TCP/JSON overhead (measure client `time.perf_counter()` separately).
- `load_duration` (`ns`): Weight load + context init + synchronous eviction of prior model. **Limitation observed:** non-zero even when warm (`16.81 ms`); therefore residency state MUST be tracked via `GET /api/ps` pre/post rather than `load_duration > 0`.
- `prompt_eval_count` (`tokens`) & `prompt_eval_duration` (`ns`): Prompt prefill rate = `count / (duration / 1e9)`. **Limitation observed:** identical prompts reuse KV/prefix cache (`45.69 ms -> 15.76 ms`), so cold-prefill probes must vary a nonce prefix.
- `eval_count` (`tokens`) & `eval_duration` (`ns`): Decode rate = `count / (duration / 1e9)`. **Limitation:** short generations (`<32` tokens) are dominated by overhead; fix prompts to elicit `>=128` output tokens (`num_predict=256`, `temperature=0.0`, `seed=42`).
- `/api/ps`: `size` (bytes), `size_vram` (bytes; `size_vram / size` verifies `100%` GPU vs `0%` CPU), `context_length`, `expires_at`. Snapshot-only; pair with `nvidia-smi` and Win32/psutil RAM sampling.

### Experimental Matrix (Run Only After Model Pull Approval)
1. **Fix `num_ctx=2048` (and test `4096` if headroom allows)** and **`OLLAMA_MAX_LOADED_MODELS=1`** for Profile P1 (GPU) and **`options.num_gpu=0`** for Profile P2 (CPU-only, after closing background apps to free `>=8 GiB` RAM).
2. **Cold Load (R1):** Ensure `/api/ps` is empty (`keep_alive=0`, 2 s settle). Send fixed prompt (~128 input tokens, ~128 output tokens). Repeat `3x` per model.
3. **Warm Prefill & Decode (R2):** Model resident (`keep_alive="5m"`). `1` warmup + `5` repetitions at 3 prompt lengths (`~128`, `~512`, `~1536` tokens with unique nonce prefix), fixed `num_predict=256`.
4. **Sequential Switching (R3):** Small resident → request Large (`S → L`), pause 1 s, snapshot `/api/ps`, RAM, VRAM → request Small (`L → S`). Repeat `3` cycles under both `keep_alive="5m"` (capacity eviction) and `keep_alive=0`.

## 9. D1–D12 Specification Decision Audit

| ID | Decision | Recommended Choice | Technical Justification | Dependencies | Hardware Data Needed First? |
|---|---|---|---|---|---|
| **D1** | Headline question | **E vs F (step vs request)** | Cleanest matched baseline; isolates step-level granularity from feature/validator quality. | Shared features, validators, corpus | No |
| **D2** | Residency-aware cost | **Include + ablate (`E` vs `E−residency`)** | Core thesis and differentiator on consumer hardware. | `/api/ps` tracking, `OLLAMA_MAX_LOADED_MODELS=1` | Yes (verify swap latency > decode delta) |
| **D3** | Model pair | **OPEN — Recommend `qwen2.5:1.5b` or `3b` + `qwen2.5:7b` (Q4_K_M)** | Strong JSON compliance, same family, forces VRAM swap on 8 GiB GPU. *(Alternative `qwen3:1.7b + 4b` if host RAM cannot be freed for P2.)* | User pull approval, `OLLAMA_MAX_LOADED_MODELS=1` | **Yes** (Stage 0 profiling of load, prefill, decode, VRAM, RAM) |
| **D4** | Hardware profiles | **Two (`P1` GPU-offload + `P2` CPU-only), P2 scoped cleanly** | Earns "hardware-aware" claim (RQ5) without a second PC; P2 requires freeing host RAM first. | Host RAM `>=8 GiB` free; pre-registered P2 scope | **Yes** (measure P2 tok/s to verify runtime budget) |
| **D5** | Dataset size | **120 tasks (grow to 150 only if pilot is fast)** | 120 tasks = 72 held-out test tasks; fits 7–8 week budget at 22–25 h/wk. | P1 + P2 throughput | Yes (runtime budget check) |
| **D6** | Split | **40/60 dev/test by document family** | Prevents template/policy leakage; requires grouping into 4 major categories to hit `>=15` test tasks/category. | Frozen corpus & family manifest | No |
| **D7** | Learned router | **Ablation only (logistic regression)** | Tests RQ4 without risking schedule or interpretability. | 40% dev calibration traces | No |
| **D8** | Quality margin | **`-3 pts` non-inferiority** | Rigorous margin if deterministic + rubric scoring uses 0–100 scale; verify variance on 30-task pilot. | Scoring scale definition | No (pilot variance check in Week 3) |
| **D9** | Live demo | **Static HTTPS replay site first; live lite demo optional in Week 8** | Replay site never breaks for recruiters; free CPU container hosts change limits unpredictably. | Frozen `traces.jsonl` | No |
| **D10** | At-rest encryption | **Fernet (`cryptography`) on trace/checkpoint payloads** | Pure/prebuilt wheels on Windows Python 3.13; avoids `SQLCipher` C-build friction on Windows. | `cryptography` pkg, env key | No |
| **D11** | Result signing | **SHA-256 manifest + `minisign` (if binary approved)** | Lightweight, offline-verifiable integrity without OIDC complexity; hashes alone as fallback. | `minisign` install or `sigstore` | No |
| **D12** | UI | **Static HTML/JS replay site (+ optional local Streamlit)** | Zero-backend HTTPS deployment; matches D9 & Section 10. | `traces.jsonl` schema | No |

## 10. Spec Inconsistencies, Feasibility Risks & Blockers
1. **Host RAM bottleneck (`3.39–3.42 GiB` free of `15.73 GiB`) — BLOCKER for CPU-only `7B–8B`:** Currently cannot load a `7B–8B` model on CPU-only (Profile P2) without pagefile thrashing. Background apps must be closed to free `>=7–8 GiB` RAM before P2 profiling/runs.
2. **Simultaneous residency vs `OLLAMA_MAX_LOADED_MODELS`:** If a smaller pair (`1.7B + 4B`) fits in 8 GiB VRAM simultaneously, Ollama won't evict unless `OLLAMA_MAX_LOADED_MODELS=1` or `keep_alive` expires. Server concurrency/residency settings must be explicitly pinned and logged.
3. **Compute time mismatch on full P1 + P2 matrix:** `120 tasks × 6 strategies × 3 repeats` = `2,160` runs (plus `1,440` ablation runs). Running the entire matrix on CPU-only P2 could take tens of hours. Spec needs explicit pre-registered P2 scope (e.g., E vs F + E−residency or fewer repeats if P2 tok/s is slow).
4. **Category count math (`8` types vs `>=15` test tasks/major category):** `60%` of `120` = `72` test tasks. `72 / 8 = 9 < 15`. `PREREGISTRATION.md` must explicitly define the **4 major evaluation categories** (grouping the 8 subtypes) so `4 × 15 = 60 <= 72` holds mathematically.
5. **Template DAG vs "tool selection" injection test (Section 6):** Because W1/W2 use fixed typed DAGs, planted document text cannot alter the DAG edge itself; injection tests must explicitly target **argument/parameter hijacking, unauthorized expression injection, and forced false-refusal/exfiltration in model outputs**.
6. **Tooling gaps:** `uv` is not installed, `minisign` is absent, and no Git repo exists yet.
7. **Windows `SQLCipher` friction:** Avoid `SQLCipher` on Windows Python 3.13 in favor of `Fernet` (D10).

## 11. Files Created or Modified
- Created: [HARDWARE.md](file:///C:/switchboard/docs/HARDWARE.md)
- Created: [LEDGER.md](file:///C:/switchboard/docs/LEDGER.md)
- Created: [STAGE_0_REPORT.md](file:///C:/switchboard/docs/STAGE_0_REPORT.md)
- Unmodified: [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf)
- Scratch scripts (outside project workspace, in conversation scratch dir): `audit_hw.py`, `smoke_test.py`

## 12. Stage 0 Acceptance Checklist
- [x] Workspace inspected and original spec preserved unchanged.
- [x] Spec SHA-256 calculated and recorded (`17720CC2...`).
- [x] Git status checked and reported (no repo yet).
- [x] Read-only Windows hardware, OS, CPU, RAM, GPU, driver, CUDA, and disk audit completed with actual outputs.
- [x] Software toolchain (`python`, `git`, `uv`, `ollama`) audited; missing `uv` reported.
- [x] Ollama service reachability, installed models, and `/api/ps` residency inspected.
- [x] Minimal smoke test executed on existing `qwen3:4b-instruct-2507-q4_K_M` and unloaded cleanly afterward.
- [x] Hardware feasibility analyzed across all 6 modes + 3 candidate model pairs proposed with explicit caveats.
- [x] Controlled profiling protocol designed with Ollama telemetry units & limitations.
- [x] Decisions D1–D12 and spec inconsistencies/risks audited without silently finalizing open choices.
- [x] Evidence documented in `docs/HARDWARE.md`, `docs/LEDGER.md`, `docs/STAGE_0_REPORT.md`.

## 13. Concepts the Author Must Understand (Viva Prep)
1. **Cold load vs warm inference vs eviction swap:** Why `load_duration` (`6.20 s` in smoke test) dwarfs short inference (`~53 ms`) and why `load_duration > 0` alone does not prove cold load (`16.81 ms` when warm).
2. **VRAM (`size_vram`) vs Host RAM (`GlobalMemoryStatusEx`) & WDDM spill:** Why `16 GiB` installed RAM ≠ `3.39 GiB` available RAM, and how Windows WDDM spills into shared RAM if VRAM saturates.
3. **Analytical break-even swap rate ($s^*$):** When step-level savings $(\text{large} - \text{small})$ per cheap step are erased by swap overhead $\text{load}(m)$ as escalation/swap rate rises.
4. **Ollama `keep_alive` & `OLLAMA_MAX_LOADED_MODELS`:** How residency lifetime creates or suppresses swaps.
5. **KV prefix caching caveat:** Why identical repeated prompts show artificially faster `prompt_eval_duration` (`45.69 ms -> 15.76 ms`) and how nonce prefixes prevent measurement leakage.
6. **Non-inferiority & paired bootstrap CIs:** Why Switchboard tests quality within a `-3 pt` margin via paired task resampling rather than assuming equal accuracy.

## 14. Exact Next Actions Requiring User Approval
1. **Confirm Decisions D1–D12** (especially **D3** candidate model pair, **D4** whether P2 CPU-only runs on a scoped subset or full matrix, and **D10/D11** Fernet + minisign).
2. **Approve installing `uv`** (and optionally `minisign` if D11 uses signing).
3. **Approve initializing Git** in `C:\switchboard` (`git init`, `.gitignore`) and committing Stage 0 docs.
4. **Approve pulling the chosen Stage 0 model pair** in Ollama (e.g., `qwen2.5:1.5b-instruct-q4_K_M` / `3b` + `qwen2.5:7b-instruct-q4_K_M`, ~5.7–6.7 GB download; `371.12 GiB` free on `C:\`).
5. **Confirm freeing host RAM (`>=8 GiB` available)** before running Profile P2 (CPU-only) profiling probes.
6. **Approve running the Stage 0 controlled profiling script** (`R1/R2/R3`) to populate `TBD` numbers in `HARDWARE.md` and proceed to Stage 1.
