# Switchboard v3 — Stage 0 & 0.1 Report (`STAGE_0_REPORT.md`)

**Date:** 2026-12-04 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)  
**Status:** **Stage 0.1 Acceptance Gate PASSED (GPU Profile `P1` verified; CPU Profile `P2` deferred).** Stopped prior to Stage 1 per instructions.

---

## 1. Stage 0.1 Environment, Git & Model Verification
- **Working directory:** `C:\switchboard` (`specs/Switchboard_v3_Build_Spec.pdf` hash verified unchanged).
- **Tooling installed:** `uv 0.13.12` (`%USERPROFILE%\.local\bin\uv.exe`) and `Python 3.12.16` in isolated `C:\switchboard\.venv`. System `Python 3.13.3` preserved untouched.
- **Git repository:** Initialized in `C:\switchboard` (no remote, no push). Initial commit `e832c92` contains `.gitignore`, `specs/Switchboard_v3_Build_Spec.pdf`, `docs/DECISIONS.md`, `docs/HARDWARE.md`, `docs/LEDGER.md`, and `docs/STAGE_0_REPORT.md`.
- **Approved models pulled & verified (existing `qwen3:4b-instruct-2507-q4_K_M` preserved untouched):**
  - `qwen2.5:1.5b-instruct-q4_K_M` — digest `65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b`, `986,061,892` B (`986 MB`), `1.5B` `Q4_K_M`, `context_length=32768`.
  - `qwen2.5:7b-instruct-q4_K_M` — digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`, `4,683,087,332` B (`4.7 GB`), `7.6B` `Q4_K_M`, `context_length=32768`.

## 2. Profiling Harness & Raw Evidence Locations
- Reusable bounded script: [profile_hardware.py](file:///C:/switchboard/scripts/profile_hardware.py)
- Smoke gate raw JSONL + summary: [stage0_smoke.jsonl](file:///C:/switchboard/bench/results/stage0_smoke.jsonl), [stage0_smoke_summary.json](file:///C:/switchboard/bench/results/stage0_smoke_summary.json)
- Full `R1`–`R4` raw JSONL + summary: [stage0_profile.jsonl](file:///C:/switchboard/bench/results/stage0_profile.jsonl), [stage0_summary.json](file:///C:/switchboard/bench/results/stage0_summary.json)
- Full hardware tables & ledger: [HARDWARE.md](file:///C:/switchboard/docs/HARDWARE.md), [LEDGER.md](file:///C:/switchboard/docs/LEDGER.md), [DECISIONS.md](file:///C:/switchboard/docs/DECISIONS.md)

## 3. Summary of Stage 0.1 Measured GPU Findings (`P1`, `num_ctx=2048`, `num_predict=160`)
- **Smoke gate:** Both models loaded `100%` into VRAM with zero errors (`1.5B`: `3.42 s` cold wall, `157.42 tok/s`, `1558 MiB` VRAM; `7B`: `5.50 s` cold wall, `51.34 tok/s`, `4924 MiB` VRAM).
- **R1 Cold Load (`n=3`):**
  - `1.5B`: median load `1956.02 ms`, median wall `2926.13 ms`, decode `176.37 tok/s`.
  - `7B`: median load `4498.45 ms`, median wall `6666.30 ms`, decode `53.30 tok/s`.
- **R2 Warm Inference (`1` warmup + `n=9` across `169–1760` input tokens):**
  - `1.5B`: warm `load_duration` median `17.13 ms`; prefill median `10767.00 tok/s` (`9455.87` → `11198.28`); decode median `186.65 tok/s` (`191.54` → `181.03`).
  - `7B`: warm `load_duration` median `19.56 ms`; prefill median `2708.29 tok/s` (`3183.27` → `2602.62`); decode median `52.94 tok/s` (`53.67` → `51.85`).
- **R3 Controlled Single-Model Switching (`n=3` cycles, request-scoped `keep_alive=0` verified via `/api/ps`):**
  - `S → L`: median load `4707.97 ms`, median wall `6823.31 ms` (HTTP unload `19.3–31.8 ms`).
  - `L → S`: median load `2719.88 ms`, median wall `3648.42 ms` (HTTP unload `13.5–42.9 ms`).
- **R4 Coexistence Probe (no prior unload):**
  - **Both `1.5B` (`1.032 GiB`) and `7B` (`4.317 GiB`) coexisted `100%` in VRAM (`6079 MiB` / `8188 MiB` total, sampled min host RAM `2.7083 GiB`).**
- **Host RAM & VRAM envelope:**
  - Single `7B` sampled peak VRAM `4924 MiB` (`3034–3264 MiB` remaining); sampled min host RAM `2.7083 GiB`.
  - Coexistent `1.5B + 7B` sampled peak VRAM `6079 MiB`; sampled min host RAM `2.7083 GiB`.

## 4. Feasibility Verdict & Critical Methodological Findings
- **Verdict for GPU Profile `P1`:** **FEASIBLE AND APPROVED.** `qwen2.5:1.5b-instruct-q4_K_M` + `qwen2.5:7b-instruct-q4_K_M` fit comfortably in `8188 MiB` VRAM (`100%` GPU offload), show a strong `3.53x` decode / `3.98x` prefill separation, and completed `37` controlled runs in `152.51 s` with zero errors.
- **Key Experimental Finding (R4 Coexistence):** Because both models fit simultaneously in VRAM at `num_ctx=2048` (`6079 / 8188 MiB`), Ollama's default configuration will NOT automatically evict `1.5B` when `7B` loads. To test Switchboard's residency-aware break-even thesis (`RQ2`, `RQ3`) cleanly, Stage 2+ must explicitly run under controlled residency regimes (e.g., request-scoped `keep_alive=0` / explicit eviction or an explicitly approved `OLLAMA_MAX_LOADED_MODELS=1` profile) and compare against warm co-residency.
- **Estimated P1 Benchmark Runtime:** `~2.5–3.6 hours` for `72` held-out tasks × `6` strategies × `3` repeats (`1,296` runs), plus `~1.3–2.4 hours` for `3`–`4` ablations (`~3.8–6.0 hours` total **[ESTIMATED]**).
- **Deferred / Remaining Limitations:**
  - CPU-only Profile `P2` is unmeasured (`TBD`) and blocked until host RAM is freed to `>=8 GiB`.
  - `R2` actual prompt token counts (`169–171`, `629–631`, `1758–1760`) slightly exceeded nominal `128/512/1536` targets.
  - `explicit_unload_prev_ms` (`~790–829 ms`) includes a fixed `750 ms` harness settle sleep; pure HTTP unload was `13.5–42.9 ms`.
  - Sampling interval (`200 ms`) captures sampled peaks, not sub-200 ms transients.
