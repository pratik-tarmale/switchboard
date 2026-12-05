"""Typed, deterministic Decimal calculator for Switchboard v3 W1 workflows.

Provides a strictly allowlisted, bounded set of arithmetic and policy-math
operations using isolated ``decimal.Decimal`` arithmetic (never binary floats,
``eval``, ``exec``, shell commands, or LLM calls).
"""

from __future__ import annotations

import re
from decimal import (
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from enum import StrEnum

from pydantic import Field, StrictBool, StrictInt, ValidationError, field_validator, model_validator

from switchboard.contracts import StrictContractModel

MAX_OPERATIONS = 16
MAX_OPERANDS_PER_STEP = 8
MAX_DECIMAL_PLACES = 6
MAX_MAGNITUDE = Decimal("1000000000")  # 1e9 absolute bound
DECIMAL_CONTEXT_PRECISION = 28

_STEP_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_DECIMAL_STR_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")


class CalculatorOperation(StrEnum):
    """Explicit allowlist of arithmetic operations supported by W1."""

    ADD = "add"
    SUBTRACT = "subtract"
    MULTIPLY = "multiply"
    DIVIDE = "divide"
    PERCENTAGE_OF = "percentage_of"
    RATIO_PERCENT = "ratio_percent"
    MIN = "min"
    MAX = "max"


class RoundingMode(StrEnum):
    """Explicitly documented rounding policies."""

    HALF_UP = "ROUND_HALF_UP"
    HALF_EVEN = "ROUND_HALF_EVEN"


class CalculatorErrorKind(StrEnum):
    """Structured error categories returned by the deterministic calculator."""

    INVALID_INPUT = "invalid_input"
    DIVISION_BY_ZERO = "division_by_zero"
    VALUE_OUT_OF_BOUNDS = "value_out_of_bounds"
    ARITHMETIC_ERROR = "arithmetic_error"


_BINARY_EXACT_OPS = frozenset(
    {
        CalculatorOperation.SUBTRACT,
        CalculatorOperation.DIVIDE,
        CalculatorOperation.PERCENTAGE_OF,
        CalculatorOperation.RATIO_PERCENT,
    }
)


def parse_strict_decimal(value: object) -> Decimal:
    """Parse an exact finite Decimal within bounds, rejecting bool, float, NaN, and Inf."""
    if isinstance(value, bool):
        raise ValueError("boolean values are not valid numeric operands")
    if isinstance(value, float):
        raise ValueError(
            "binary float values are rejected for deterministic/monetary arithmetic; "
            "pass Decimal, int, or a plain decimal string"
        )
    if isinstance(value, int):
        if value.bit_length() > 64 or abs(value) > 1_000_000_000:
            raise ValueError(f"integer operand {value!r} exceeds MAX_MAGNITUDE ({MAX_MAGNITUDE})")
        dec = Decimal(value)
    elif isinstance(value, Decimal):
        dec = value
    elif isinstance(value, str):
        if len(value) > 64:
            raise ValueError("decimal string exceeds maximum length (64 characters)")
        stripped = value.strip()
        if not stripped or len(stripped) > 40 or not _DECIMAL_STR_RE.match(stripped):
            raise ValueError(f"invalid decimal literal: {value!r}")
        try:
            dec = Decimal(stripped)
        except InvalidOperation as exc:
            raise ValueError(f"unparseable decimal literal: {value!r}") from exc
    else:
        raise ValueError(f"unsupported operand type: {type(value).__name__}")

    if not dec.is_finite():
        raise ValueError("non-finite Decimal values (NaN/Infinity) are forbidden")
    if abs(dec) > MAX_MAGNITUDE:
        raise ValueError(f"operand magnitude {dec} exceeds MAX_MAGNITUDE ({MAX_MAGNITUDE})")

    exp = dec.as_tuple().exponent
    if isinstance(exp, int) and exp < -MAX_DECIMAL_PLACES:
        raise ValueError(
            f"operand fractional precision ({-exp} places) exceeds max ({MAX_DECIMAL_PLACES})"
        )
    return dec


class LiteralOperand(StrictContractModel):
    """Exact Decimal literal operand."""

    value: Decimal

    @field_validator("value", mode="before")
    @classmethod
    def _validate_decimal(cls, raw: object) -> Decimal:
        return parse_strict_decimal(raw)


class StepOperandRef(StrictContractModel):
    """Acyclic reference to an earlier step's quantized output in the same request."""

    ref_step_id: str = Field(min_length=1, max_length=32)

    @field_validator("ref_step_id")
    @classmethod
    def _validate_ref_id(cls, value: str) -> str:
        if not _STEP_ID_RE.match(value):
            raise ValueError("ref_step_id must match ^[A-Za-z0-9_-]{1,32}$")
        return value


type CalculatorOperand = LiteralOperand | StepOperandRef


class CalculatorStep(StrictContractModel):
    """Single bounded arithmetic operation with explicit precision and rounding."""

    step_id: str = Field(min_length=1, max_length=32)
    operation: CalculatorOperation
    operands: tuple[CalculatorOperand, ...] = Field(min_length=2, max_length=MAX_OPERANDS_PER_STEP)
    decimal_places: StrictInt = Field(default=2, ge=0, le=MAX_DECIMAL_PLACES)
    rounding: RoundingMode = Field(default=RoundingMode.HALF_UP)

    @field_validator("step_id")
    @classmethod
    def _validate_step_id(cls, value: str) -> str:
        if not _STEP_ID_RE.match(value):
            raise ValueError("step_id must match ^[A-Za-z0-9_-]{1,32}$")
        return value

    @model_validator(mode="after")
    def _validate_arity(self) -> CalculatorStep:
        if self.operation in _BINARY_EXACT_OPS and len(self.operands) != 2:
            raise ValueError(
                f"operation '{self.operation.value}' requires exactly 2 operands, "
                f"got {len(self.operands)}"
            )
        return self


class CalculatorRequest(StrictContractModel):
    """Validated batch of <= 16 ordered arithmetic steps."""

    request_id: str = Field(min_length=1, max_length=64)
    steps: tuple[CalculatorStep, ...] = Field(min_length=1, max_length=MAX_OPERATIONS)

    @model_validator(mode="after")
    def _validate_acyclic_step_refs(self) -> CalculatorRequest:
        seen_ids: set[str] = set()
        for step in self.steps:
            if step.step_id in seen_ids:
                raise ValueError(f"duplicate step_id: {step.step_id!r}")
            for operand in step.operands:
                if isinstance(operand, StepOperandRef) and operand.ref_step_id not in seen_ids:
                    raise ValueError(
                        f"step '{step.step_id}' references unknown or non-preceding step "
                        f"'{operand.ref_step_id}'"
                    )
            seen_ids.add(step.step_id)
        return self


class CalculatorError(StrictContractModel):
    """Structured error returned on invalid inputs or arithmetic failures."""

    kind: CalculatorErrorKind
    message: str = Field(min_length=1)
    step_id: str | None = None


class CalculatorStepOutput(StrictContractModel):
    """Deterministic rounded result of one calculator step."""

    step_id: str = Field(min_length=1)
    operation: CalculatorOperation
    resolved_operands: tuple[str, ...]
    value: Decimal
    formatted_value: str
    decimal_places: StrictInt
    rounding: RoundingMode


class CalculatorResult(StrictContractModel):
    """Structured output returned by ``DeterministicCalculator``."""

    request_id: str = Field(min_length=1)
    ok: StrictBool
    steps: tuple[CalculatorStepOutput, ...] = ()
    final_value: Decimal | None = None
    final_formatted: str | None = None
    error: CalculatorError | None = None

    @model_validator(mode="after")
    def _validate_consistency(self) -> CalculatorResult:
        if self.ok:
            if self.error is not None:
                raise ValueError("error must be None when ok=True")
            if not self.steps or self.final_value is None or self.final_formatted is None:
                raise ValueError("successful result must include steps and final_value")
        else:
            if self.error is None:
                raise ValueError("error must be present when ok=False")
            if self.steps or self.final_value is not None or self.final_formatted is not None:
                raise ValueError("failed result must not expose partial steps or final_value")
        return self


def _rounding_constant(mode: RoundingMode) -> str:
    return ROUND_HALF_UP if mode == RoundingMode.HALF_UP else ROUND_HALF_EVEN


class _BoundsExceededError(Exception):
    """Internal signal for intermediate fold magnitude overflow."""


class DeterministicCalculator:
    """Pure, isolated-context Decimal calculator for W1 policy math.

    Each step rounds its own result to ``step.decimal_places`` using
    ``step.rounding``; subsequent steps referencing it via ``StepOperandRef``
    consume that quantized step value so step outputs and audit logs match.
    """

    def execute(self, request: CalculatorRequest) -> CalculatorResult:
        """Evaluate ``request.steps`` deterministically with bounded Decimal arithmetic."""
        resolved_values: dict[str, Decimal] = {}
        outputs: list[CalculatorStepOutput] = []

        with localcontext(Context(prec=DECIMAL_CONTEXT_PRECISION)):
            for step in request.steps:
                try:
                    values = [
                        resolved_values[op.ref_step_id]
                        if isinstance(op, StepOperandRef)
                        else op.value
                        for op in step.operands
                    ]
                    raw_value = self._apply_operation(step.operation, values)
                    if not raw_value.is_finite():
                        return CalculatorResult(
                            request_id=request.request_id,
                            ok=False,
                            error=CalculatorError(
                                kind=CalculatorErrorKind.ARITHMETIC_ERROR,
                                message="Calculation produced non-finite value",
                                step_id=step.step_id,
                            ),
                        )
                    if abs(raw_value) > MAX_MAGNITUDE:
                        return CalculatorResult(
                            request_id=request.request_id,
                            ok=False,
                            error=CalculatorError(
                                kind=CalculatorErrorKind.VALUE_OUT_OF_BOUNDS,
                                message=(
                                    f"Intermediate value {raw_value} exceeds MAX_MAGNITUDE "
                                    f"({MAX_MAGNITUDE})"
                                ),
                                step_id=step.step_id,
                            ),
                        )

                    quant = Decimal(10) ** -step.decimal_places
                    rounded = raw_value.quantize(quant, rounding=_rounding_constant(step.rounding))
                    if rounded == Decimal(0):
                        # Normalize signed -0.00 to canonical non-negative zero at given scale.
                        rounded = Decimal(0).quantize(quant)
                    if abs(rounded) > MAX_MAGNITUDE:
                        return CalculatorResult(
                            request_id=request.request_id,
                            ok=False,
                            error=CalculatorError(
                                kind=CalculatorErrorKind.VALUE_OUT_OF_BOUNDS,
                                message=(
                                    f"Rounded value {rounded} exceeds MAX_MAGNITUDE "
                                    f"({MAX_MAGNITUDE})"
                                ),
                                step_id=step.step_id,
                            ),
                        )
                except _BoundsExceededError as exc:
                    return CalculatorResult(
                        request_id=request.request_id,
                        ok=False,
                        error=CalculatorError(
                            kind=CalculatorErrorKind.VALUE_OUT_OF_BOUNDS,
                            message=str(exc),
                            step_id=step.step_id,
                        ),
                    )
                except DivisionByZero:
                    return CalculatorResult(
                        request_id=request.request_id,
                        ok=False,
                        error=CalculatorError(
                            kind=CalculatorErrorKind.DIVISION_BY_ZERO,
                            message=f"Division by zero in step '{step.step_id}'",
                            step_id=step.step_id,
                        ),
                    )
                except (InvalidOperation, Overflow, ValueError) as exc:
                    return CalculatorResult(
                        request_id=request.request_id,
                        ok=False,
                        error=CalculatorError(
                            kind=CalculatorErrorKind.ARITHMETIC_ERROR,
                            message=f"Arithmetic failure in step '{step.step_id}': {exc}",
                            step_id=step.step_id,
                        ),
                    )

                resolved_values[step.step_id] = rounded
                outputs.append(
                    CalculatorStepOutput(
                        step_id=step.step_id,
                        operation=step.operation,
                        resolved_operands=tuple(str(v) for v in values),
                        value=rounded,
                        formatted_value=f"{rounded:.{step.decimal_places}f}",
                        decimal_places=step.decimal_places,
                        rounding=step.rounding,
                    )
                )

        final_step = outputs[-1]
        return CalculatorResult(
            request_id=request.request_id,
            ok=True,
            steps=tuple(outputs),
            final_value=final_step.value,
            final_formatted=final_step.formatted_value,
            error=None,
        )

    @staticmethod
    def _apply_operation(operation: CalculatorOperation, values: list[Decimal]) -> Decimal:
        if operation == CalculatorOperation.ADD:
            total = Decimal(0)
            for v in values:
                total += v
                if abs(total) > MAX_MAGNITUDE:
                    raise _BoundsExceededError(
                        f"Intermediate sum {total} exceeds MAX_MAGNITUDE ({MAX_MAGNITUDE})"
                    )
            return total
        if operation == CalculatorOperation.SUBTRACT:
            return values[0] - values[1]
        if operation == CalculatorOperation.MULTIPLY:
            prod = Decimal(1)
            for v in values:
                prod *= v
                if abs(prod) > MAX_MAGNITUDE:
                    raise _BoundsExceededError(
                        f"Intermediate product {prod} exceeds MAX_MAGNITUDE ({MAX_MAGNITUDE})"
                    )
            return prod
        if operation == CalculatorOperation.DIVIDE:
            if values[1] == 0:
                raise DivisionByZero("divisor is zero")
            return values[0] / values[1]
        if operation == CalculatorOperation.PERCENTAGE_OF:
            return (values[0] / Decimal(100)) * values[1]
        if operation == CalculatorOperation.RATIO_PERCENT:
            if values[1] == 0:
                raise DivisionByZero("denominator is zero")
            return (values[0] / values[1]) * Decimal(100)
        if operation == CalculatorOperation.MIN:
            return min(values)
        if operation == CalculatorOperation.MAX:
            return max(values)
        raise ValueError(f"Unsupported calculator operation: {operation}")


def safe_calculate(raw_payload: object) -> CalculatorResult:
    """Validate an untrusted tool payload and execute deterministically without raising."""
    req_id = "invalid-request"
    if isinstance(raw_payload, dict):
        raw_id = raw_payload.get("request_id")
        if isinstance(raw_id, str) and raw_id.strip():
            req_id = raw_id.strip()[:64]
    try:
        request = CalculatorRequest.model_validate(raw_payload)
    except (ValidationError, ValueError, TypeError) as exc:
        return CalculatorResult(
            request_id=req_id,
            ok=False,
            error=CalculatorError(
                kind=CalculatorErrorKind.INVALID_INPUT,
                message=f"Invalid calculator request: {str(exc)[:240]}",
            ),
        )
    return DeterministicCalculator().execute(request)
