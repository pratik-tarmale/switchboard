# ADR-0004: Timing Units and Telemetry Semantics

**Status:** Accepted (Stage 1A)  
**Date:** 2026-12-04

## Context
Stage 0 and Stage 0.1 profiling revealed three measurement pitfalls in Ollama telemetry:
1. Warm requests still report small non-zero `load_duration` (`~17–20 ms`), so `load_duration > 0` cannot classify cold vs warm starts.
2. Coercing missing API fields to `0` hides missing telemetry and causes division-by-zero or fake zero latencies.
3. Bundling artificial harness settling delays (`750 ms`) with HTTP `keep_alive=0` unloads (`~13–43 ms`) distorts switching overhead.

## Decision
1. Store all raw timing fields in `TimingAndTokenTelemetry` as **integer nanoseconds** (`*_ns`), matching Ollama's native nanosecond scale without floating-point rounding drift; expose millisecond and `tok/s` views as derived read-only properties.
2. Keep missing or malformed server metrics as `None` (never `0`) and tag provenance explicitly via `TelemetrySource` (`measured`, `simulated`, `unavailable`) plus `InferenceResult.is_simulated`.
3. Classify cold vs warm solely from pre-request `/api/ps` `ResidencyObservation` (`NOT_RESIDENT` vs `RESIDENT` vs `UNKNOWN`).
4. Separate pure HTTP unload duration (`unload_http_ms`) from artificial settling sleep (`settle_delay_ms`) in `scripts/profile_hardware.py`.

## Consequences
- Stage 0.1 raw JSONL files remain preserved verbatim; telemetry semantics in `contracts.py` and `scripts/profile_hardware.py` prevent silent zero-coercion and simulated-vs-measured confusion in Stages 1B+.
