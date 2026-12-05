# ADR-0007: Typed Deterministic `Decimal` Calculator for W1

**Status:** Accepted (Stage 1C.1)  
**Date:** 2026-12-06

## Context
Workflow W1 (`retrieve policy → extract thresholds (JSON) → calculate (tool) → draft letter → validate`) performs monetary and policy calculations (attendance percentages, shortfall differences, late-day fee multiplication, fine caps, and net payable totals). Evaluating free-form expression strings (`eval`, `exec`) creates security and injection risks, while binary `float` arithmetic introduces representation errors on monetary values (`0.1 + 0.2 != 0.3`).

## Decision
1. **Allowlisted Operations (No Expression Parser):** Implement `DeterministicCalculator` in `src/switchboard/executors/calculator.py` with an explicit 8-operation `CalculatorOperation` enum (`add`, `subtract`, `multiply`, `divide`, `percentage_of`, `ratio_percent`, `min`, `max`). Arbitrary expressions, `eval`, `exec`, shell execution, network calls, and LLM calls are absent.
2. **Strict `Decimal` Input & Monetary Precision:** `parse_strict_decimal` accepts `Decimal`, `int` (non-`bool`), or plain decimal strings (`^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$`) and explicitly rejects `float`, `bool`, `NaN`, and `Infinity`. Calculations execute inside an isolated `decimal.localcontext(prec=28)` so global state is never mutated.
3. **Explicit Bounds & Rounding:** Bound requests to `<= 16` steps (`MAX_OPERATIONS`), `<= 8` operands per step (`MAX_OPERANDS_PER_STEP`), `<= 6` decimal places (`MAX_DECIMAL_PLACES`), and `<= 10^9` magnitude (`MAX_MAGNITUDE`). Document `ROUND_HALF_UP` (default commercial/monetary rounding) and `ROUND_HALF_EVEN`, normalizing `-0.00` to `0.00`.
4. **Acyclic Chaining & Safe Tool Wrapper:** Allow `StepOperandRef` only to preceding steps in the same `CalculatorRequest`, and expose `safe_calculate()` so malformed or adversarial JSON tool payloads return `CalculatorResult(ok=False, error=CalculatorError(kind=INVALID_INPUT))` rather than raising unhandled exceptions.

## Consequences
- Every W1 policy math step is deterministic, auditable (`resolved_operands`, `rounding`, `formatted_value`), and immune to expression injection or float drift.
- Later workflow orchestration stages can bind `DeterministicCalculator` directly to W1's `calculate` step without modifying core arithmetic contracts.
