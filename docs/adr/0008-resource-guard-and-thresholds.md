# ADR-0008: Injectable `ResourceGuard` and Hardware-Calibrated Thresholds

**Status:** Accepted (Stage 1C.2)  
**Date:** 2026-12-06

## Context
Running `qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:7b-instruct-q4_K_M` on a consumer laptop (`15.73 GiB` total RAM with `~2.45–3.75 GiB` available during desktop workloads, and `8188 MiB` dedicated GPU VRAM) risks silent CPU spill, WDDM paging, or crashes if host RAM or GPU VRAM drops below model requirements, or if monitoring probes fail. At the same time, memory occupied by already-resident models must not be double-counted against remaining free memory.

## Decision
1. **Injectable Providers & Non-Raising Snapshots:** Implement `ResourceGuard` in `src/switchboard/resource_guard.py` with `HostRamProvider` (`Win32HostRamProvider`) and `GpuVramProvider` (`NvidiaSmiVramProvider`) `Protocol`s. Missing/failed readings remain `None` (never coerced to `0`), and `ResourceGuard` catches provider exceptions and fails safely (`HOST_RAM_UNAVAILABLE` / `GPU_VRAM_UNAVAILABLE`).
2. **Hardware-Calibrated Thresholds (Stage 0.1 & 1B.3 Evidence):**
   - `1.5B` Q4_K_M (`~1170 MiB` measured VRAM delta, `~0.52–0.67 GiB` RAM drop): `1450 MiB` free VRAM, `1280 MiB` (`1.25 GiB`) available RAM.
   - `7B` Q4_K_M (`~4536 MiB` measured VRAM delta, `~0.55–0.85 GiB` RAM drop): `4850 MiB` free VRAM, `1536 MiB` (`1.50 GiB`) available RAM.
   - Warm reuse / pre-eviction floor: `256 MiB` free VRAM, `1024 MiB` (`1.0 GiB`) available RAM (aligned with the `1.0 GiB` Stage 0.1/1B.3 safety abort floor).
3. **Transition Separation Without Double-Counting:**
   - `WARM_REUSE`: checks warm safety floors only (resident weights are already reflected in `avail_bytes` and `free_mib`).
   - `PRE_EVICTION_CHECK` → `POST_EVICTION_LOAD` (`P1-A` switching): verifies warm safety before unloading the prior approved model, then verifies full `COLD_LOAD` thresholds *after* `/api/ps` confirms eviction.
   - `COEXISTENCE_LOAD` (`P1-B`): checks headroom only for the newly loading target model (never adding already-resident models' sizes).
4. **No Destructive Side Effects:** `ResourceGuard` never terminates external processes, modifies global Ollama config, or evicts unrelated models.

## Consequences
- Live `OllamaExecutor` automatically enforces `ResourceGuard.create_default()` when no mock/custom guard is injected, while offline unit tests run deterministically with injected providers and zero OS/GPU dependencies.
