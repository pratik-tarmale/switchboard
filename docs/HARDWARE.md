# Switchboard v3 — Hardware & Environment Audit (`HARDWARE.md`)

**Stage:** 0 (Hardware and Environment Feasibility Audit)  
**Audit Date:** 2026-12-04 (local time, IST `+05:30`)  
**Authoritative Spec:** `specs/Switchboard_v3_Build_Spec.pdf`  
**Spec SHA-256:** `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`

> **Evidence Rule:** Every value below is tagged as **[MEASURED]** (directly observed in tool output during Stage 0), **[ESTIMATED]** (engineering projection with caveats), or **`TBD`** (not yet measured). Do not treat estimates as runtime measurements.

---

## 1. Host Hardware Inventory (Measured)

| Component | Measured Value | Source / Command |
|---|---|---|
| **OS (Platform)** | `Windows-11-10.0.26200-SP0 AMD64` (`64bit WindowsPE`) **[MEASURED]** | Python `platform.platform()`, `platform.machine()`, `platform.architecture()` |
| **OS Registry Metadata** | ProductName: `Windows 10 Home Single Language`, DisplayVersion: `25H2`, Build: `26200` **[MEASURED]** *(Note: Windows 11 builds report `Windows 10` in the legacy `ProductName` registry key)* | `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion` |
| **CPU Model** | `Intel(R) Core(TM) i7-14650HX` **[MEASURED]** | `HKLM\HARDWARE\DESCRIPTION\System\CentralProcessor\0` (`ProcessorNameString`) |
| **Physical Cores** | `16` **[MEASURED]** | Win32 `GetLogicalProcessorInformationEx` (`RelationProcessorCore`) |
| **Logical Processors** | `24` **[MEASURED]** | Python `os.cpu_count()` |
| **Installed Physical RAM** | `16,890,322,944` bytes (`15.73 GiB`, ~16 GB nominal) **[MEASURED]** | Win32 `GlobalMemoryStatusEx` (`ullTotalPhys`) |
| **Available Physical RAM (pre-test)** | `3,670,331,392` bytes (`3.42 GiB`, `MemoryLoad: 78%`) at initial check; `3,639,971,840` bytes (`3.39 GiB`, `MemoryLoad: 78%`) immediately before smoke test **[MEASURED]** | Win32 `GlobalMemoryStatusEx` (`ullAvailPhys`) |
| **GPU Model** | `NVIDIA GeForce RTX 4060 Laptop GPU` **[MEASURED]** | `nvidia-smi --query-gpu=...` |
| **GPU Dedicated VRAM** | `8188 MiB` (`~8.00 GiB`) total **[MEASURED]** | `nvidia-smi` |
| **GPU VRAM (Idle Baseline)** | `506 MiB` used / `7452 MiB` free (`0%` util, `47°C`) at first check; `383 MiB` used / `7575 MiB` free (`0%` util) before smoke test **[MEASURED]** | `nvidia-smi` |
| **GPU Power Cap / Temp** | `50W` cap (`P8` idle `3W`), `47°C` idle **[MEASURED]** | `nvidia-smi` |
| **NVIDIA Driver / CUDA** | Driver `560.94`, CUDA `12.6` (`WDDM` mode) **[MEASURED]** | `nvidia-smi` |
| **Project Drive (`C:\`)** | Total: `1,021,821,579,264` B (`951.65 GiB`), Used: `623,335,911,424` B (`580.53 GiB`), Free: `398,485,667,840` B (`371.12 GiB`) **[MEASURED]** | Python `shutil.disk_usage('C:\\')` |

### Command Caveats Observed
- `Get-CimInstance Win32_OperatingSystem / Win32_Processor / Win32_VideoController` failed inside the restricted agent sandbox with `Access to a CIM resource was not available to the client`, and `Get-PSDrive C` returned blank `Used`/`Free` fields. Hardware metrics were instead read via Win32 APIs (`ctypes.windll.kernel32`), Windows Registry (`winreg`), `shutil.disk_usage`, and `nvidia-smi`.

---

## 2. Software Environment (Measured)

| Tool | Status / Version | Path / Notes |
|---|---|---|
| **Python** | `Python 3.13.3` **[MEASURED]** | `C:\Users\tarma\AppData\Local\Programs\Python\Python313\python.exe` (also WindowsApps shim). `py -0p` reported `No installed Pythons found!`. |
| **Git** | `git version 2.53.0.windows.1` **[MEASURED]** | No `.git` repository exists in `C:\switchboard` or `C:\switchboard\specs`. |
| **uv** | **Not installed** (`CommandNotFoundException`, not in pip or `~/.local/bin` / `~/.cargo/bin`) **[MEASURED]** | Required by Section 9 of spec; install requires user approval. |
| **Ollama CLI & Service** | `0.40.19`, service reachable at `http://127.0.0.1:11434` (`{"version":"0.40.19"}`) **[MEASURED]** | `C:\Users\tarma\AppData\Local\Programs\Ollama\ollama.exe`. Note: sandbox blocks localhost sockets, so Ollama API calls ran outside sandbox with user approval. |

---

## 3. Installed Local Models (Measured)

Only one model is currently installed in Ollama (`ollama list` / `GET /api/tags`):

| Field | Value |
|---|---|
| **Name / Tag** | `qwen3:4b-instruct-2507-q4_K_M` **[MEASURED]** |
| **Short ID** | `0edcdef34593` **[MEASURED]** |
| **Full Digest** | `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0` **[MEASURED]** |
| **On-Disk Size** | `2,497,293,803` bytes (`2.5 GB` decimal / `2.33 GiB` binary) **[MEASURED]** |
| **Format / Runner** | `gguf` / `ggml` (`llamacpp` reported in `/api/ps`) **[MEASURED]** |
| **Family / Params / Quant** | `qwen3` / `4.0B` / `Q4_K_M` **[MEASURED]** |
| **Max Context / Embedding** | `262144` / `2560` **[MEASURED]** |
| **Capabilities** | `["tools", "thinking", "completion"]` **[MEASURED]** |
| **Currently Resident (`/api/ps`)** | None (`[]`) before and after Stage 0 smoke test **[MEASURED]** |

---

## 4. Stage 0 Minimal Smoke Test (Measured)

**Target:** `qwen3:4b-instruct-2507-q4_K_M` (`0edcdef34593...`)  
**Payload:** `prompt="Reply with exactly the single word READY."`, `stream=false`, `keep_alive="2m"`, `options={"num_ctx": 2048, "num_predict": 32, "temperature": 0.0, "seed": 42}`

| Metric | Pre-Test | Cold Request | Warm Request | After Unload (`keep_alive=0`) |
|---|---|---|---|---|
| **Response (`done_reason`)** | — | `"READY"` (`stop`) | `"READY"` (`stop`) | `done: true` |
| **Client Wall Time (s)** | — | `6.3289` | `0.0589` | `0.0168` |
| **`total_duration` (ms)** | — | `6292.48` | `53.36` | — |
| **`load_duration` (ms)** | — | `6202.78` | `16.81` | — |
| **`prompt_eval_count` (tok)** | — | `16` | `16` | — |
| **`prompt_eval_duration` (ms)** | — | `45.69` (`~350.2 tok/s`) | `15.76` (`~1015.4 tok/s`) | — |
| **`eval_count` (tok)** | — | `2` | `2` | — |
| **`eval_duration` (ms)** | — | `20.76` (`~96.4 tok/s`*) | `12.74` (`~157.0 tok/s`*) | — |
| **`/api/ps` Resident Size** | `[]` | `2,876,160,081` B (`2.68 GiB`) | `2,876,160,081` B (`2.68 GiB`) | `[]` |
| **`/api/ps` VRAM (`size_vram`)** | `0` | `2,876,160,081` B (`100%` GPU) | `2,876,160,081` B (`100%` GPU) | `0` |
| **GPU VRAM Used / Free (MiB)** | `383 / 7575` | `3237 / 4721` (`+2854 MiB`) | `3237 / 4721` | `383 / 7575` |
| **Avail. Host RAM (GiB)** | `3.390` (`78%` load) | `2.626` (`83%` load) | `2.697` (`82%` load) | `3.211` (`79%` load) |

\* *Caveat:* `eval_count = 2` tokens is too short for steady-state decode throughput (`tok/s`); full decode/prefill rates for all candidate models remain **`TBD`** until the full Stage 0 profiling protocol runs on approved models.

---

## 5. Hardware Feasibility Summary

1. **Quantized small model (`1.5B–4B` Q4_K_M):**
   - **GPU-offloaded:** **FEASIBLE.** Measured `4B Q4_K_M` uses `2.68 GiB` in `/api/ps` (`+2.79 GiB` VRAM via `nvidia-smi`) at `num_ctx=2048`, leaving `4.61 GiB` VRAM free.
   - **CPU-only:** **TIGHT** under current `3.39 GiB` free host RAM (`4B` needs ~3.0–3.5 GiB RAM including runtime/KV overhead; `1.5B–3B` estimated ~1.5–2.9 GiB **[ESTIMATED]**).
2. **Larger quantized model (`7B–8B` Q4_K_M):**
   - **GPU-offloaded:** **FEASIBLE WITH BOUNDED CONTEXT.** Estimated `~5.3–6.2 GiB` VRAM at `num_ctx=2048–4096` **[ESTIMATED]** fits inside `7.28–7.40 GiB` free VRAM. `14B Q4_K_M` (~9 GB) will spill to system RAM and is NOT feasible.
   - **CPU-only:** **CURRENTLY BLOCKED BY IDLE RAM (`3.39–3.42 GiB` free).** Requires freeing host RAM to `>=7–8 GiB` free (closing background apps) before running Profile P2, otherwise Windows pagefile thrashing will invalidate timings.
3. **Sequential switching (Small ↔ Large):**
   - **FEASIBLE (GPU).** Expected primary switching behavior on 8 GiB VRAM. Observe host RAM closely (`qwen3:4b` load temporarily reduced free host RAM by `~0.76 GiB`).
4. **Simultaneous model residency:**
   - **NOT FEASIBLE IN VRAM** for `1.5B–4B + 7B–8B` (`~6.8–8.7 GiB` > `7.40 GiB` free VRAM **[ESTIMATED]**). Setting `OLLAMA_MAX_LOADED_MODELS=1` is recommended to guarantee deterministic eviction rather than unpredictable partial CPU spill.
5. **GPU-offloaded profile (P1):** **FEASIBLE** (confirmed `100%` VRAM offload in smoke test).
6. **CPU-only profile (P2):** **CONDITIONALLY FEASIBLE** (via `num_gpu=0`), contingent on freeing host RAM (`>=7–8 GiB` free) and scoping P2 run count to fit within schedule.

---

## 6. Stage 0 Unmeasured Quantities (`TBD`)

- Load time, prefill rate (`tok/s`), decode rate (`tok/s`), peak VRAM, and peak RAM for the selected small + large model pair across prompt lengths (`128`, `512`, `1536` tokens) and `num_ctx=2048/4096`: **`TBD`**
- Sequential `S → L` and `L → S` swap latency (both GPU Profile P1 and CPU-only Profile P2): **`TBD`**
- Embedding model (`sentence-transformers`) RAM footprint alongside resident LLM: **`TBD`**
