# Switchboard v3 — Stage 1 Completion Report (`STAGE_1_REPORT.md`)

**Date:** 2026-12-06 (IST)  
**Authoritative Spec:** [Switchboard_v3_Build_Spec.pdf](file:///C:/switchboard/specs/Switchboard_v3_Build_Spec.pdf) (SHA-256: `17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)  
**Stage 1 Status:** **Stage 1 COMPLETE (1A → 1B → 1C → 1D).** Stage 1D artifacts remain uncommitted for review; Stage 2 (workflows, retrieval, routing) has not begun.

---

## 1. Stage 1 Milestone & Commit History

| Stage / Task | Commit | Summary |
|---|---|---|
| **Stage 0 & 0.1** | `e832c92`, `c94868a` | Initial audit, `D1–D12` decisions, `uv`/`Python 3.12`, Qwen 2.5 `1.5B`+`7B` `R1–R4` profiling |
| **Stage 1A** | `a9da7db` | `pyproject.toml`, `uv.lock`, strict Pydantic v2 contracts, `P1-A`/`P1-B` config, `InferenceExecutor` `Protocol`, `MockExecutor`, profiler helpers, `ADR-0001`–`0004` |
| **Task 1B.1 / 1B.1R** | `36def40` | Bounded synchronous `OllamaHttpTransport`, strict wire parsers, clamped socket timeouts + 4-checkpoint deadlines, `ADR-0005` |
| **Task 1B.2** | `abeedfe` | `OllamaExecutor` with `/api/tags` digest check, pre/post `/api/ps`, `P1-A`/`P1-B` residency control, unrelated model protection, `ADR-0006` |
| **Task 1B.3** | `be4a679` | Bounded live `OllamaExecutor` validation (`11/11`), async `keep_alive=0` teardown polling, opt-in `@pytest.mark.live` suite |
| **Task 1C.1** | `69b54da` | Typed deterministic `Decimal` calculator (`DeterministicCalculator`, `safe_calculate`), bounds, context isolation, `ADR-0007` |
| **Task 1C.2** | `0c961ff` | Injectable `ResourceGuard`, hardware-calibrated `ResourcePolicy` (tightened to `1024 MiB` RAM / `256 MiB` VRAM warm floors), `probe_wall_ns`, `ADR-0008` |
| **Stage 1D** | *Uncommitted atop `0c961ff`* | Live `ResourceGuard` + `OllamaExecutor` validation (`stage1d_*_20261205T201526Z.*`), `.github/workflows/ci.yml`, `STAGE_1_REPORT.md`, `LEDGER.md` |

---

## 2. Architecture Implemented in Stage 1

- **Configuration & Contracts ([config.py](file:///C:/switchboard/src/switchboard/config.py), [contracts.py](file:///C:/switchboard/src/switchboard/contracts.py)):**
  - Pinned Stage 0.1 digests (`qwen2.5:1.5b-instruct-q4_K_M` `65ec06548149...`, `qwen2.5:7b-instruct-q4_K_M` `845dbda0ea48...`), `HARDWARE_VALIDATED_MAX_CTX = 2048`, `approved_keep_alives = ("5m",)`, strict scalar types (`StrictInt`, `StrictFloat`, `StrictBool`, `allow_inf_nan=False`), integer-nanosecond telemetry (`None` when missing), `ExecutionStatus` vs `TaskTerminalOutcome`, and `ExecutionOverheadNs`.
- **Transport & Executors ([ollama_transport.py](file:///C:/switchboard/src/switchboard/executors/ollama_transport.py), [ollama.py](file:///C:/switchboard/src/switchboard/executors/ollama.py), [mock.py](file:///C:/switchboard/src/switchboard/executors/mock.py), [base.py](file:///C:/switchboard/src/switchboard/executors/base.py)):**
  - `OllamaHttpTransport`: restricted to `http://127.0.0.1:11434` / `localhost:11434`, `trust_env=False`, `follow_redirects=False`, zero implicit retries, byte limits (`256 KiB` req / `1 MiB` resp), best-effort wall-clock deadlines across 4 checkpoints, and `MockTransport` forbidden from emitting `TelemetrySource.MEASURED`.
  - `OllamaExecutor`: enforces profile bounds, `/api/tags` digest verification, pre/post `/api/ps` residency checks, `P1-A` single-slot eviction with bounded async teardown polling, `P1-B` coexistence, unrelated model protection (preserving `qwen3:4b-instruct-2507-q4_K_M`), and cumulative timeout propagation.
- **Deterministic W1 Tool ([calculator.py](file:///C:/switchboard/src/switchboard/executors/calculator.py)):**
  - Allowlisted 8-operation `Decimal` calculator inside an isolated `Context(prec=28)`, bounded to `16` operations, `8` operands/step, `6` decimal places, and `10^9` magnitude, with `ROUND_HALF_UP`/`ROUND_HALF_EVEN` and `safe_calculate()`.
- **Resource Safety ([resource_guard.py](file:///C:/switchboard/src/switchboard/resource_guard.py)):**
  - Injectable `HostRamProvider` (`Win32HostRamProvider`) and `GpuVramProvider` (`NvidiaSmiVramProvider`), calibrated thresholds (`1450/4850 MiB` VRAM, `1280/1536 MiB` RAM, `256 MiB / 1024 MiB` warm floors), and transition separation (`WARM_REUSE`, `COLD_LOAD`, `PRE_EVICTION_CHECK`, `POST_EVICTION_LOAD`, `COEXISTENCE_LOAD`) without double-counting resident models.
- **CI ([ci.yml](file:///C:/switchboard/.github/workflows/ci.yml)):** Free GitHub Actions workflow running `uv sync --locked`, `ruff check .`, `ruff format --check .`, `mypy src`, and offline `pytest -q -rs`.

---

## 3. Stage 1D Live Measurements (`run_id: 20261205T201526Z`)

Raw artifacts: [stage1d_live_20261205T201526Z.jsonl](file:///C:/switchboard/bench/results/stage1d_live_20261205T201526Z.jsonl), [stage1d_summary_20261205T201526Z.json](file:///C:/switchboard/bench/results/stage1d_summary_20261205T201526Z.json).

- **Resource-Probe Latency (`n=10` probes):**
  - `Win32HostRamProvider`: median **`0.018 ms`**, max `0.027 ms`.
  - `NvidiaSmiVramProvider`: median **`50.882 ms`**, max `80.595 ms`.
  - `ResourceGuard` total step overhead: median **`60.661 ms`** (`39.12–65.87 ms` single check; `88.66–116.30 ms` dual pre/post-eviction check).
- **`P1-A` (`Small → Small → Large → Small`):**
  - `p1-a-step-1-small` (`cold_load`): `2913.456 ms` (`1310 MiB` VRAM, `3.375 GiB` avail RAM).
  - `p1-a-step-2-small` (`warm_reuse`): `328.133 ms` (`1310 MiB` VRAM, `3.398 GiB` avail RAM).
  - `p1-a-step-3-large` (`pre_eviction_check` + `post_eviction_load`, evicted `1.5B`): `6145.002 ms` (`4676 MiB` VRAM, `3.331 GiB` avail RAM).
  - `p1-a-step-4-small` (`pre_eviction_check` + `post_eviction_load`, evicted `7B`): `3469.175 ms` (`1310 MiB` VRAM, `3.473 GiB` avail RAM).
- **`P1-B` (`Small → Large → Small → Large`):**
  - `p1-b-step-5-small` (`cold_load`): `2392.991 ms` (`1310 MiB` VRAM, `3.480 GiB` avail RAM).
  - `p1-b-step-6-large` (`coexistence_load`, zero eviction): `4799.390 ms` (`5845 MiB` VRAM, `2.875 GiB` avail RAM).
  - `p1-b-step-7-small` (`warm_reuse`, both resident): `373.174 ms` (`5845 MiB` VRAM, `2.871 GiB` avail RAM).
  - `p1-b-step-8-large` (`warm_reuse`, both resident): `877.607 ms` (`5845 MiB` VRAM, `2.872 GiB` avail RAM).
- **Cleanup & Injections:** `resident_after_final_cleanup: []`; VRAM restored to `142 MiB` used / `7816 MiB` free; injected `insufficient_host_ram` and `insufficient_gpu_vram` aborted cleanly via `RESOURCE_GUARD_ABORT`.

---

## 4. Stage 1 Acceptance Checklist & Limitations

- [x] Locked Python 3.12 environment (`uv.lock`, `uv sync --locked`) with zero Stage 2+ dependency leakage.
- [x] Strict immutable contracts separating executor status from task correctness, and simulated vs measured telemetry.
- [x] Bounded synchronous Ollama HTTP transport + strict parsers (`ADR-0005`).
- [x] Live-capable `OllamaExecutor` supporting `P1-A` single-slot eviction/verification and `P1-B` coexistence while protecting unrelated models (`ADR-0006`).
- [x] Typed deterministic `Decimal` calculator for W1 (`ADR-0007`).
- [x] Injectable `ResourceGuard` calibrated to measured GPU/RAM evidence (`ADR-0008`).
- [x] Live validation recorded in unique timestamped JSONL/summary files without overwriting historical evidence.
- [x] Free GitHub Actions CI configured (`.github/workflows/ci.yml`), zero paid services, unpushed.
- **Limitations:** `NvidiaSmiVramProvider` subprocess adds `~51 ms` per check; synchronous HTTP enforces best-effort deadlines; CPU-only Profile `P2` remains deferred (`TBD`); hosted GitHub Actions CI (`.github/workflows/ci.yml`) remains unverified because no remote repository is configured or pushed.
