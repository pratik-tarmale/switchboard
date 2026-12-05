# ADR-0005: Synchronous Ollama HTTP Transport and Strict Wire Parsing

**Status:** Accepted (Stage 1B.1)  
**Date:** 2026-12-05

## Context
Stage 1B needs a reliable HTTP boundary for local Ollama (`http://127.0.0.1:11434`) before implementing the live `OllamaExecutor` and residency controller. Standard `urllib` lacks clean injectable transport testing and granular timeout controls, while unconstrained HTTP clients risk proxy leaks, redirect hijacking, implicit retries that distort latency measurements, and silent crashes on malformed payloads.

## Decision
1. **Dependency (`httpx`):** Add `httpx>=0.28,<1.0` locked in `uv.lock`. `httpx.Client` provides `trust_env=False`, `follow_redirects=False`, explicit socket-level `httpx.Timeout`, `HTTPTransport(retries=0)`, and `httpx.MockTransport` for deterministic offline testing.
2. **Localhost Restriction:** `validate_local_ollama_url` restricts endpoints to plain HTTP on `127.0.0.1` or `localhost` port `11434` with no embedded credentials, paths, or queries.
3. **Socket Timeouts vs Best-Effort Wall-Clock Deadline:** Distinguish HTTPX's per-operation socket timeouts (`connect_timeout_s`, `read_timeout_s`, `write_timeout_s`, `pool_timeout_s`) from `total_deadline_s` tracked via `time.perf_counter_ns()`. Per-request socket timeouts are clamped to the remaining execution budget (`min(socket_timeout, remaining_s)`), and the deadline is checked pre-stream, after headers, during chunked body reads, after body completion, and after JSON parsing so an expired request is never returned as `ok=True`. Because synchronous Python HTTP calls cannot preemptively interrupt an in-flight blocking socket syscall mid-read, `total_deadline_s` provides a **best-effort deadline, not guaranteed mid-syscall cancellation**.
4. **Bounded Sizes & Non-Raising Envelope:** Reject oversized serialized requests (`max_request_bytes`) prior to I/O, stream response bytes up to `max_response_bytes`, and return `TransportResult` with structured `ExecutionError` objects instead of raising unhandled transport exceptions.
5. **Strict Wire Parsing & Provenance:** Parse `/api/version`, `/api/tags`, `/api/ps`, and non-streaming `/api/generate` (`stream=False`, `done=True`) using strict scalar checks (`StrictInt`, `StrictBool`), preserving missing metrics as `None`, rejecting `size_vram > size` or `model != name`, distinguishing an empty `/api/ps` list (`NOT_RESIDENT`) from a failed `/api/ps` query (`UNKNOWN`), never inferring cold/warm from `load_duration`, and forbidding `httpx.MockTransport` from emitting `TelemetrySource.MEASURED`.

## Consequences
- Transport failures cannot trigger secondary unhandled exceptions in callers or residency checks.
- Stage 1B.2+ can build the live `OllamaExecutor` and `P1-A` residency controller cleanly atop `OllamaHttpTransport`.
