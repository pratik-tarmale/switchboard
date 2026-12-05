# ADR-0003: Executor Abstraction and Dependency Injection

**Status:** Accepted (Stage 1A)  
**Date:** 2026-12-04

## Context
Switchboard v3 must run deterministic, offline unit and fault-injection tests in CI while executing against the live local Ollama HTTP API for real benchmark profiles (`P1-A` single-model residency and `P1-B` simultaneous residency).

## Decision
Define `InferenceExecutor` in `src/switchboard/executors/base.py` as a `@runtime_checkable` `typing.Protocol` with two methods (`observe_residency` and `execute`), paired with an in-memory `MockExecutor` in `src/switchboard/executors/mock.py`.

## Rationale (Protocol vs ABC)
`Protocol` enables structural subtyping verified statically by `mypy --strict`: any future `OllamaExecutor` (Stage 1B) or fault-injecting test double only needs to match the method signatures without inheritance coupling.

## Consequences
- Downstream runtime/router components will accept `InferenceExecutor` via dependency injection.
- All Stage 1A tests verify success, timeout, unavailable model, malformed output vs malformed API response, and missing telemetry with zero sleeps and zero network I/O.
