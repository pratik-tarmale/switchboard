# Switchboard v3 — Hardware & Environment Audit (`HARDWARE.md`)

**Stages:** 0 (Initial Audit) & 0.1 (Controlled GPU Profiling)  
**Audit Date:** 2026-12-04 (local time, IST `+05:30`)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf)  
**Spec SHA-256:** `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`

> **Evidence Rule:** Every value below is tagged as **[MEASURED]** (directly observed in tool/script output), **[ESTIMATED]** (engineering projection with explicit formula/caveats), or **`TBD`** (not yet measured). Snapshot memory (`ram_before`/`ram_after`, `gpu_before`/`gpu_after`) is explicitly distinguished from 200 ms sampled peaks (`sampled_peak_during_call`).

---

## 1. Host Hardware Inventory (Measured)

| Component | Measured Value | Source / Command |
|---|---|---|
| **OS (Platform)** | `Windows-11-10.0.26200-SP0 AMD64` (`64bit WindowsPE`), DisplayVersion `25H2`, Build `26200` **[MEASURED]** | Python `platform`, `winreg` |
| **CPU Model** | `Intel(R) Core(TM) i7-14650HX` (`16` physical cores / `24` logical processors) **[MEASURED]** | `winreg`, `GetLogicalProcessorInformationEx`, `os.cpu_count()` |
| **Installed Physical RAM** | `16,890,322,944` bytes (`15.73 GiB`, ~16 GB nominal) **[MEASURED]** | Win32 `GlobalMemoryStatusEx` |
| **Available RAM (Idle Baseline)** | `3.42 GiB` (Stage 0 initial); `3.40 GiB` (Stage 0.1 start); `3.76–3.89 GiB` before smoke/R4 **[MEASURED]** | Win32 `GlobalMemoryStatusEx` |
| **GPU Model** | `NVIDIA GeForce RTX 4060 Laptop GPU` (`WDDM`, `50W` cap) **[MEASURED]** | `nvidia-smi` |
| **GPU Dedicated VRAM** | `8188 MiB` (`~8.00 GiB`) total; `376–506 MiB` used / `7452–7582 MiB` free at idle **[MEASURED]** | `nvidia-smi` |
| **NVIDIA Driver / CUDA** | Driver `560.94`, CUDA `12.6` **[MEASURED]** | `nvidia-smi` |
| **Project Drive (`C:\`)** | Total `951.65 GiB`, Free `371.12 GiB` (`398,490,488,832` B at Stage 0.1 start) **[MEASURED]** | `shutil.disk_usage('C:\\')` |

---

## 2. Software Environment (Measured)

| Tool | Status / Version | Path / Notes |
|---|---|---|
| **System Python** | `Python 3.13.3` **[MEASURED]** *(preserved untouched)* | `%USERPROFILE%\AppData\Local\Programs\Python\Python313\python.exe` |
| **Project Python (`.venv`)** | `Python 3.12.16` via `uv` **[MEASURED]** | `C:\switchboard\.venv\Scripts\python.exe` (`cpython-3.12.16-windows-x86_64-none`) |
| **uv** | `uv 0.13.12 (093e301bd 2026-12-01)` **[MEASURED]** | `%USERPROFILE%\.local\bin\uv.exe` |
| **Git** | `git version 2.53.0.windows.1` **[MEASURED]** | Local repo initialized in `C:\switchboard` (no remote) |
| **Ollama** | `0.40.19` (`http://127.0.0.1:11434`) **[MEASURED]** | `%USERPROFILE%\AppData\Local\Programs\Ollama\ollama.exe` |

---

## 3. Installed Local Models (Measured via `/api/tags`)

| Role | Tag | Short ID | Full SHA-256 Digest | Size on Disk | Params / Quant | Context / Runner |
|---|---|---|---|---|---|---|
| **Small Tier (Approved D3)** | `qwen2.5:1.5b-instruct-q4_K_M` | `65ec06548149` | `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b` | `986,061,892` B (`986 MB`) **[MEASURED]** | `1.5B` / `Q4_K_M` | `32768` / `ggml` |
| **Large Tier (Approved D3)** | `qwen2.5:7b-instruct-q4_K_M` | `845dbda0ea48` | `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e` | `4,683,087,332` B (`4.7 GB`) **[MEASURED]** | `7.6B` / `Q4_K_M` | `32768` / `ggml` |
| **Preserved External (BAFFLE)** | `qwen3:4b-instruct-2507-q4_K_M` | `0edcdef34593` | `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0` | `2,497,293,803` B (`2.5 GB`) **[MEASURED]** | `4.0B` / `Q4_K_M` | `262144` / `ggml` |

---

## 4. Stage 0.1 GPU Smoke Gate (`bench/results/stage0_smoke.jsonl`, Measured)

Configuration: `num_ctx=2048`, `num_predict=48`, `temperature=0.0`, `seed=42`, `keep_alive="5m"`, unloaded between and after runs (`0` failures).

| Model | Cold Wall (s) | `load_duration` (ms) | Prompt / Eval Tok | Prefill (`tok/s`) | Decode (`tok/s`) | `/api/ps` VRAM (`ratio`) | Snapshot VRAM (`MiB`) | Sampled Min RAM (`GiB`) |
|---|---|---|---|---|---|---|---|---|
| `qwen2.5:1.5b-instruct-q4_K_M` | `3.4247` | `3015.60` | `125` / `47` | `1639.26` | `157.42` | `1,108,565,032` B (`1.0`) | `388 -> 1558` | `3.0962` |
| `qwen2.5:7b-instruct-q4_K_M` | `5.4962` | `4632.91` | `123` / `36` | `851.74` | `51.34` | `4,635,859,352` B (`1.0`) | `388 -> 4924` | `2.9210` |

Both models passed with `100%` GPU offload (`gpu_offload_ratio = 1.0`) and safe VRAM/RAM margins.

---

## 5. Stage 0.1 Controlled GPU Matrix (`bench/results/stage0_profile.jsonl`, Measured)

Configuration: `num_ctx=2048`, `num_predict=160`, `temperature=0.0`, `seed=42`, `keep_alive="5m"`, `timeout=120s`, unique per-run nonce prefix (`[BENCH_NONCE=...]`) to avoid KV prefix caching. Total records: `37` (`0` failures, `0` short-generation warnings; all generated responses `96–160` tokens). Elapsed wall time: `152.51 s`.

### 5.1 R1 (Cold Load, `n=3` per model) & R2 (Warm, `1` warmup + `n=3` per prompt length)

| Metric | `qwen2.5:1.5b-instruct-q4_K_M` | `qwen2.5:7b-instruct-q4_K_M` |
|---|---|---|
| **R1 Cold Wall Median** | `2926.13 ms` (`2.93 s`) | `6666.30 ms` (`6.67 s`) |
| **R1 Cold `load_duration` Median** | `1956.02 ms` (`[2382.95, 1956.02, 1919.14]`) | `4498.45 ms` (`[4477.65, 4498.45, 4508.53]`) |
| **R1 Cold Decode Rate Median** | `176.37 tok/s` (`160` tok) | `53.30 tok/s` (`104` tok) |
| **R2 Warm `load_duration` Median** | `17.13 ms` *(warm handle overhead)* | `19.56 ms` *(warm handle overhead)* |
| **R2 Warm Overall Median (`n=9`)** | Prefill `10767.00 tok/s` · Decode `186.65 tok/s` | Prefill `2708.29 tok/s` · Decode `52.94 tok/s` |
| **R2 Warm @ `~128` target (`171`/`169` actual)** | Wall `920.94 ms` · Prefill `9455.87` · Decode `191.54 tok/s` (`160` tok) | Wall `2133.83 ms` · Prefill `3183.27` · Decode `53.67 tok/s` (`104–109` tok) |
| **R2 Warm @ `~512` target (`631`/`629` actual)** | Wall `973.83 ms` · Prefill `10767.00` · Decode `186.65 tok/s` (`160` tok) | Wall `3042.75 ms` · Prefill `2785.74` · Decode `52.94 tok/s` (`110–146` tok) |
| **R2 Warm @ `~1536` target (`1760`/`1758` actual)** | Wall `1127.29 ms` · Prefill `11198.28` · Decode `181.03 tok/s` (`160` tok) | Wall `3403.56 ms` · Prefill `2602.62` · Decode `51.85 tok/s` (`118–139` tok) |
| **`/api/ps` Resident Size (`gpu_offload_ratio`)** | `1,108,565,032` B (`1.032 GiB`, `1.0`) | `4,635,859,352` B (`4.317 GiB`, `1.0`) |
| **Snapshot Max VRAM / Sampled Peak VRAM** | `1554 MiB` / `1554 MiB` | `4924 MiB` / `4924 MiB` |
| **Snapshot Min RAM / Sampled Min RAM** | `2.9790 GiB` / `2.9682 GiB` | `2.7405 GiB` / `2.7083 GiB` |

### 5.2 R3 (Sequential Switching Under Controlled Single-Model Residency, `n=3` cycles)

Explicit request-scoped unload (`POST /api/generate {"model": prev, "keep_alive": 0}` + `/api/ps` verification) before each switch:
- **HTTP Unload Call (`keep_alive=0`) Latency:** `0.0135–0.0429 s` (`13.5–42.9 ms`) **[MEASURED]** *(note: harness also waited `750 ms` settle time, reported as `explicit_unload_prev_ms` medians `828.96 ms` `S→L` and `789.61 ms` `L→S`)*.
- **Small → Large (`1.5B → 7B`) Switch (`n=3`):**
  - `load_duration` median: **`4707.97 ms`** (`[4850.50, 4658.53, 4707.97]`, `+209.52 ms` vs R1 cold)
  - Total request wall median: **`6823.31 ms`** (`[7421.31, 6630.49, 6823.31]`, `96–126` tok generated)
- **Large → Small (`7B → 1.5B`) Switch (`n=3`):**
  - `load_duration` median: **`2719.88 ms`** (`[2813.41, 2719.88, 2638.59]`, `+763.86 ms` vs R1 cold)
  - Total request wall median: **`3648.42 ms`** (`[3784.96, 3648.42, 3602.82]`, `160` tok generated)

### 5.3 R4 (Coexistence Behavior Without Unloading, `num_ctx=2048`)

- **Step 1 (`1.5B` loaded):** `/api/ps` `1.032 GiB` (`100%` GPU), `nvidia-smi` `376 -> 1544 MiB` (sampled peak `1544 MiB`), RAM `3.887 -> 3.367 GiB` (sampled min `3.343 GiB`).
- **Step 2 (`7B` requested without unloading `1.5B`):**
  - **Result:** **Both models coexisted `100%` in GPU VRAM simultaneously** (`gpu_offload_ratio = 1.0` for both!).
  - `/api/ps` showed `qwen2.5:7b-instruct-q4_K_M` (`4.317 GiB`) AND `qwen2.5:1.5b-instruct-q4_K_M` (`1.032 GiB`) both resident (`5.350 GiB` combined model+KV allocation).
  - `nvidia-smi` VRAM: `1544 -> 6079 MiB` used (sampled peak `6079 MiB` / `8188 MiB` total, leaving `~2109 MiB` total headroom); RAM `3.365 -> 2.777 GiB` (sampled min `2.708 GiB`).
  - **Experimental implication:** Under default Ollama concurrency at `num_ctx=2048`, `1.5B` and `7B` do **not** auto-evict each other. Therefore, Switchboard's swap/residency experiments must explicitly control single-slot residency (e.g., request-scoped `keep_alive=0` / explicit eviction, larger `num_ctx`, or documented `OLLAMA_MAX_LOADED_MODELS=1` profile) and compare against multi-model `keep_alive` retention.

---

## 6. Initial Benchmark Runtime Estimate (Projected from Measured P1 Rates)

- **Compute speedups (warm, `1.5B` vs `7B`):** `3.53x` faster decode (`186.65` vs `52.94 tok/s`), `3.98x` faster prefill (`10767.0` vs `2708.3 tok/s`).
- **Per-step cost example (`500` input tok, `140` output tok) **[ESTIMATED from measured rates]**:**
  - Warm `1.5B`: `500/10767 + 140/186.65 + 0.03s ≈ 0.83 s`
  - Warm `7B`: `500/2708.3 + 140/52.94 + 0.03s ≈ 2.86 s` (delta `~2.03 s/step` saved by `1.5B`)
  - Single-slot swap round-trip (`S → L` `4.71 s` + `L → S` `2.72 s` = `7.43 s`) exceeds ~3.6 steps of compute savings — confirming the break-even trade-off is measurable on this GPU.
- **Full held-out benchmark estimate (`72` tasks × `6` strategies × `3` repeats = `1,296` runs, assuming avg `~3` LLM steps/run + `0.3 s` retrieval/SQLite overhead) **[ESTIMATED]**:**
  - At blended `~7–10 s/run` (mixing warm and swap-incurring strategies): **`~2.5 to 3.6 hours`** (`150–216 min`).
  - Plus `3`–`4` ablations (`648–864` runs): **`+1.3 to 2.4 hours`**.
  - **Total P1 held-out + ablations:** **`~3.8 to 6.0 hours`**.
- **CPU-only Profile (`P2`):** **`TBD`** (deferred; `P2` runtime cannot be estimated until host RAM `>=8 GiB` is freed and CPU-only profiling runs).
