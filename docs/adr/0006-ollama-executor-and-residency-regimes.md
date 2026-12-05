# ADR-0006: Live-Capable `OllamaExecutor` and `P1-A`/`P1-B` Residency Semantics

**Status:** Accepted (Stage 1B.2)  
**Date:** 2026-12-06

## Context
Stage 1B.1 delivered a bounded HTTP transport (`OllamaHttpTransport`) and strict response parsers. Stage 1B.2 introduces `OllamaExecutor` satisfying the `InferenceExecutor` `Protocol` while enforcing Stage 0.1 findings:
1. Both `qwen2.5:1.5b-instruct-q4_K_M` and `qwen2.5:7b-instruct-q4_K_M` coexist in 8 GiB VRAM at `num_ctx=2048` (`6079 / 8188 MiB`), so `P1-A` single-slot residency must be enforced explicitly by the executor rather than relying on Ollama auto-eviction or global service configuration changes.
2. An unrelated model (`qwen3:4b-instruct-2507-q4_K_M`, used by BAFFLE) resides in the local Ollama instance and must never be unloaded.

## Decision
1. **Preflight & Identity Verification:** `OllamaExecutor.execute` validates `SwitchboardConfig.validate_request_for_profile` (`num_ctx <= 2048`, pinned tag/digest, and `keep_alive in approved_keep_alives`), then queries `GET /api/tags` to confirm the target tag is installed and its actual digest matches the pinned digest before any inference call.
2. **Pre/Post Residency & Safe Failure:** `GET /api/ps` is queried before and after inference. If pre-inference residency is `UNKNOWN`, `OllamaExecutor` aborts safely without calling `/api/generate`. If post-inference `/api/ps` fails after a completed `/api/generate`, `residency_after` is truthfully recorded as `ResidencyStatus.UNKNOWN` without raising.
3. **`P1-A` vs `P1-B` Without Global Changes:**
   - Under `P1-A`, consecutive requests to the same resident model reuse residency (`keep_alive="5m"`). When switching between Switchboard's two approved models, `OllamaExecutor` unloads **only** the other approved model via `post_unload` (`keep_alive=0`), verifies its absence via `GET /api/ps`, aborts safely if eviction fails, and keeps the target model resident afterward. Unrelated models are never touched.
   - Under `P1-B`, both approved models may remain resident simultaneously without eviction.
4. **Separated Overhead Accounting:** `ExecutionOverheadNs` on `InferenceResult` records `executor_total_wall_ns` separately from `tags_check_ns`, `residency_before_ns`, `eviction_ns`, `eviction_verify_ns`, `inference_http_ns`, and `residency_after_ns`.

## Consequences
- Every safety check (identity mismatch, context bound, unapproved `keep_alive`, failed eviction, unknown pre-residency) returns a structured `InferenceResult(status=FAILED)` with zero hidden retries or fallback escalation.
- Live GPU integration verification can run against `http://127.0.0.1:11434` once Task 1B.2 is reviewed and approved.
