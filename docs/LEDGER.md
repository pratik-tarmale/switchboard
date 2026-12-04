# Switchboard v3 — Evidence Ledger (`LEDGER.md`)

> **Rule (Spec Section 0):** Every experiment, environment check, and benchmark run must record `date`, `commit`, `command`, `environment`, `result`, and `caveats`. Unmeasured values remain `TBD`.

---

## Stage 0 Entries

### Entry S0-01 — Workspace Inspection & Specification Hash
- **Date:** `2026-12-04 20:30:01–20:30:13 +05:30`
- **Commit:** `N/A (no .git repository initialized)`
- **Commands:**
  ```powershell
  Get-Location; Get-ChildItem -Force; if (Test-Path ..) { Get-ChildItem -Path .. -Force }
  Get-FileHash -Path "C:\switchboard\specs\Switchboard_v3_Build_Spec.pdf" -Algorithm SHA256 | Format-List
  git -C C:\switchboard status 2>&1; git -C C:\switchboard\specs status 2>&1
  ```
- **Environment:** Windows PowerShell in `C:\switchboard\specs` (sandboxed).
- **Result:**
  - Only `C:\switchboard\specs\Switchboard_v3_Build_Spec.pdf` (`113,488` bytes) exists under `C:\switchboard`.
  - Spec SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`.
  - Git status in both `C:\switchboard` and `C:\switchboard\specs`: `fatal: not a git repository (or any of the parent directories): .git`.
- **Caveats:** Repository not yet initialized; `bench-v1` tag does not exist.

---

### Entry S0-02 — Host Hardware, Toolchain & Disk Audit
- **Date:** `2026-12-04 20:30:23–20:31:45 +05:30`
- **Commit:** `N/A`
- **Commands:**
  ```powershell
  Get-CimInstance Win32_OperatingSystem ... # failed in sandbox
  nvidia-smi --query-gpu=name,driver_version,memory.total,memory.used,memory.free,utilization.gpu,power.limit,temperature.gpu --format=csv
  where.exe python; py -0p; python --version; git --version; uv --version; ollama --version
  python -c "import platform, os, shutil, ctypes, winreg; ..."
  python "C:\Users\tarma\.gemini\antigravity\brain\3c7250b0-dac0-4337-b1d4-ac6a33412719\scratch\audit_hw.py"
  ```
- **Environment:** Windows 11 (`10.0.26200-SP0 AMD64`), `Python 3.13.3`, sandboxed shell.
- **Result:**
  - CPU: `Intel(R) Core(TM) i7-14650HX`, `16` physical cores, `24` logical processors.
  - RAM: `16,890,322,944` B (`15.73 GiB`) installed; `3,670,331,392` B (`3.42 GiB`, `78%` load) currently available.
  - GPU: `NVIDIA GeForce RTX 4060 Laptop GPU`, `8188 MiB` VRAM (`506 MiB` used / `7452 MiB` free, `0%` util, `47°C`, `50W` cap), Driver `560.94`, CUDA `12.6`.
  - Disk `C:\`: `1,021,821,579,264` B total / `398,485,667,840` B (`371.12 GiB`) free.
  - Tools: `python 3.13.3`, `git 2.53.0.windows.1`, `ollama` client `0.40.19`, `uv` NOT installed.
- **Caveats:** `Get-CimInstance` and `Get-PSDrive` metrics were blocked/empty in the restricted sandbox; Win32 `GlobalMemoryStatusEx`, `GetLogicalProcessorInformationEx`, `winreg`, and `shutil.disk_usage` were used as verified read-only alternatives. `uv` is missing and requires user approval to install.

---

### Entry S0-03 — Ollama Service & Local Model Inventory
- **Date:** `2026-12-04 20:31:23–20:31:34 +05:30`
- **Commit:** `N/A`
- **Commands:**
  ```powershell
  ollama --version; ollama list; ollama ps
  Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/version" -TimeoutSec 3 | ConvertTo-Json -Compress
  Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 3 | ConvertTo-Json -Depth 6 -Compress
  ```
- **Environment:** Unsandboxed (`BypassSandbox: true`, user-approved) because the sandbox blocks loopback TCP `127.0.0.1:11434`.
- **Result:**
  - Ollama service reachable (`{"version":"0.40.19"}`).
  - `ollama ps`: empty (no models resident).
  - Installed model (`1`): `qwen3:4b-instruct-2507-q4_K_M`, ID `0edcdef34593`, digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`, size `2,497,293,803` B (`2.5 GB`), `gguf`/`ggml`, `4.0B`, `Q4_K_M`, `context_length: 262144`, `embedding_length: 2560`, capabilities `["tools","thinking","completion"]`.
- **Caveats:** No small (`~1–3B`) or larger (`~7–8B`) model pair is installed yet.

---

### Entry S0-04 — Minimal Stage 0 Smoke Test (`qwen3:4b-instruct-2507-q4_K_M`)
- **Date:** `2026-12-04 20:32:07–20:32:25 +05:30`
- **Commit:** `N/A`
- **Command:**
  ```powershell
  python "C:\Users\tarma\.gemini\antigravity\brain\3c7250b0-dac0-4337-b1d4-ac6a33412719\scratch\smoke_test.py"
  ```
- **Environment:** Unsandboxed (`BypassSandbox: true`), Ollama `0.40.19` on `127.0.0.1:11434`, `RTX 4060 Laptop GPU` (`7575 MiB` free VRAM pre-test), `3.390 GiB` free physical RAM pre-test, `num_ctx=2048`, `num_predict=32`, `temperature=0.0`, `seed=42`.
- **Result:**
  - Cold call: `wall=6.3289s`, `total_duration=6292.48ms`, `load_duration=6202.78ms`, `prompt_eval=16 tok in 45.69ms`, `eval=2 tok in 20.76ms`, output `"READY"`, `/api/ps` `size=size_vram=2,876,160,081 B` (`100%` GPU), VRAM used `383 -> 3237 MiB` (`+2854 MiB`), avail RAM `3.390 -> 2.626 GiB`.
  - Warm call: `wall=0.0589s`, `total_duration=53.36ms`, `load_duration=16.81ms`, `prompt_eval=16 tok in 15.76ms`, `eval=2 tok in 12.74ms`, output `"READY"`.
  - Post-unload (`keep_alive=0`): `/api/ps` empty (`[]`), VRAM restored to `383 MiB` used / `7575 MiB` free, avail RAM `3.211 GiB`.
- **Caveats:** Single short prompt (`eval_count=2`) — not representative of steady-state decode speed. Warm `load_duration` was non-zero (`16.81 ms`), and repeated prompt `prompt_eval_duration` dropped ~3x (`45.69 -> 15.76 ms`), indicating prefix/KV reuse caveats for benchmark profiling.
