"""Unit and adversarial tests for the W1 typed deterministic Decimal calculator."""

from __future__ import annotations

import decimal
from decimal import Decimal

import pytest
from pydantic import ValidationError

from switchboard.executors.calculator import (
    MAX_MAGNITUDE,
    MAX_OPERANDS_PER_STEP,
    MAX_OPERATIONS,
    CalculatorErrorKind,
    CalculatorOperation,
    CalculatorRequest,
    CalculatorResult,
    CalculatorStep,
    DeterministicCalculator,
    LiteralOperand,
    RoundingMode,
    StepOperandRef,
    safe_calculate,
)


def test_w1_chained_policy_calculation_and_determinism() -> None:
    # W1 scenario: 54/80 classes attended (67.50%), 75% required -> 7.50% shortfall;
    # 6 late days * INR 50.00 = INR 300.00, capped at INR 250.00 + base INR 1500.00 = INR 1750.00
    req = CalculatorRequest(
        request_id="w1-policy-001",
        steps=(
            CalculatorStep(
                step_id="attendance_pct",
                operation=CalculatorOperation.RATIO_PERCENT,
                operands=(LiteralOperand(value=54), LiteralOperand(value=80)),
                decimal_places=2,
            ),
            CalculatorStep(
                step_id="shortfall_pct",
                operation=CalculatorOperation.SUBTRACT,
                operands=(
                    LiteralOperand(value="75.00"),
                    StepOperandRef(ref_step_id="attendance_pct"),
                ),
                decimal_places=2,
            ),
            CalculatorStep(
                step_id="raw_fine",
                operation=CalculatorOperation.MULTIPLY,
                operands=(LiteralOperand(value=6), LiteralOperand(value="50.00")),
                decimal_places=2,
            ),
            CalculatorStep(
                step_id="capped_fine",
                operation=CalculatorOperation.MIN,
                operands=(
                    StepOperandRef(ref_step_id="raw_fine"),
                    LiteralOperand(value="250.00"),
                ),
                decimal_places=2,
            ),
            CalculatorStep(
                step_id="total_payable",
                operation=CalculatorOperation.ADD,
                operands=(
                    LiteralOperand(value="1500.00"),
                    StepOperandRef(ref_step_id="capped_fine"),
                ),
                decimal_places=2,
            ),
        ),
    )

    calc = DeterministicCalculator()
    before_global_prec = decimal.getcontext().prec
    res1 = calc.execute(req)
    res2 = calc.execute(req)
    assert decimal.getcontext().prec == before_global_prec  # global Decimal context untouched

    assert res1 == res2
    assert res1.ok is True
    assert res1.error is None
    assert res1.final_value == Decimal("1750.00")
    assert res1.final_formatted == "1750.00"
    by_id = {s.step_id: s for s in res1.steps}
    assert by_id["attendance_pct"].formatted_value == "67.50"
    assert by_id["shortfall_pct"].formatted_value == "7.50"
    assert by_id["raw_fine"].formatted_value == "300.00"
    assert by_id["capped_fine"].formatted_value == "250.00"


def test_monetary_decimal_precision_and_rounding_rules() -> None:
    calc = DeterministicCalculator()

    # Exact 0.10 + 0.20 = 0.30 (avoids binary float 0.30000000000000004)
    res_add = calc.execute(
        CalculatorRequest(
            request_id="dec-add",
            steps=(
                CalculatorStep(
                    step_id="sum",
                    operation=CalculatorOperation.ADD,
                    operands=(LiteralOperand(value="0.10"), LiteralOperand(value="0.20")),
                    decimal_places=2,
                ),
            ),
        )
    )
    assert res_add.ok is True
    assert res_add.final_value == Decimal("0.30")
    assert res_add.final_formatted == "0.30"

    # ROUND_HALF_UP vs ROUND_HALF_EVEN on 2.675 -> 2.68 (both), and 2.665 -> 2.67 vs 2.66
    res_half_up = calc.execute(
        CalculatorRequest(
            request_id="round-up",
            steps=(
                CalculatorStep(
                    step_id="pct",
                    operation=CalculatorOperation.PERCENTAGE_OF,
                    operands=(LiteralOperand(value="10"), LiteralOperand(value="26.65")),
                    decimal_places=2,
                    rounding=RoundingMode.HALF_UP,
                ),
            ),
        )
    )
    assert res_half_up.final_formatted == "2.67"

    res_half_even = calc.execute(
        CalculatorRequest(
            request_id="round-even",
            steps=(
                CalculatorStep(
                    step_id="pct",
                    operation=CalculatorOperation.PERCENTAGE_OF,
                    operands=(LiteralOperand(value="10"), LiteralOperand(value="26.65")),
                    decimal_places=2,
                    rounding=RoundingMode.HALF_EVEN,
                ),
            ),
        )
    )
    assert res_half_even.final_formatted == "2.66"

    # Negative tiny value rounds to normalized non-negative 0.00
    res_neg_zero = calc.execute(
        CalculatorRequest(
            request_id="neg-zero",
            steps=(
                CalculatorStep(
                    step_id="tiny",
                    operation=CalculatorOperation.DIVIDE,
                    operands=(LiteralOperand(value="-1"), LiteralOperand(value="1000")),
                    decimal_places=2,
                ),
            ),
        )
    )
    assert res_neg_zero.ok is True
    assert res_neg_zero.final_formatted == "0.00"


def test_boundary_values_operations_and_bounds() -> None:
    calc = DeterministicCalculator()

    # Exact MAX_OPERATIONS (16) and MAX_OPERANDS_PER_STEP (8) succeed
    steps_16 = tuple(
        CalculatorStep(
            step_id=f"s{i}",
            operation=CalculatorOperation.ADD,
            operands=tuple(LiteralOperand(value=1) for _ in range(MAX_OPERANDS_PER_STEP)),
            decimal_places=0 if i == 0 else 6,
        )
        for i in range(MAX_OPERATIONS)
    )
    res_16 = calc.execute(CalculatorRequest(request_id="max-ops", steps=steps_16))
    assert res_16.ok is True
    assert res_16.final_value == Decimal("8.000000")

    # MAX_OPERATIONS + 1 (17) rejected
    with pytest.raises(ValidationError):
        CalculatorRequest(
            request_id="too-many-ops",
            steps=steps_16
            + (
                CalculatorStep(
                    step_id="s16",
                    operation=CalculatorOperation.ADD,
                    operands=(LiteralOperand(value=1), LiteralOperand(value=1)),
                ),
            ),
        )

    # MAX_OPERANDS_PER_STEP + 1 (9) rejected
    with pytest.raises(ValidationError):
        CalculatorStep(
            step_id="too-many-ops",
            operation=CalculatorOperation.ADD,
            operands=tuple(LiteralOperand(value=1) for _ in range(MAX_OPERANDS_PER_STEP + 1)),
        )

    # Exact MAX_MAGNITUDE allowed as operand; overflow during calculation caught cleanly
    res_max = calc.execute(
        CalculatorRequest(
            request_id="max-mag",
            steps=(
                CalculatorStep(
                    step_id="edge",
                    operation=CalculatorOperation.MAX,
                    operands=(LiteralOperand(value=MAX_MAGNITUDE), LiteralOperand(value=0)),
                    decimal_places=0,
                ),
            ),
        )
    )
    assert res_max.ok is True
    assert res_max.final_value == MAX_MAGNITUDE

    res_overflow = calc.execute(
        CalculatorRequest(
            request_id="overflow",
            steps=(
                CalculatorStep(
                    step_id="boom",
                    operation=CalculatorOperation.MULTIPLY,
                    operands=(LiteralOperand(value=500_000_000), LiteralOperand(value=3)),
                ),
            ),
        )
    )
    assert res_overflow.ok is False
    assert res_overflow.error is not None
    assert res_overflow.error.kind == CalculatorErrorKind.VALUE_OUT_OF_BOUNDS


def test_division_by_zero_returns_structured_error() -> None:
    calc = DeterministicCalculator()
    for op in (CalculatorOperation.DIVIDE, CalculatorOperation.RATIO_PERCENT):
        res = calc.execute(
            CalculatorRequest(
                request_id="div-zero",
                steps=(
                    CalculatorStep(
                        step_id="z",
                        operation=op,
                        operands=(LiteralOperand(value=100), LiteralOperand(value="0.00")),
                    ),
                ),
            )
        )
        assert res.ok is False
        assert res.final_value is None
        assert res.error is not None
        assert res.error.kind == CalculatorErrorKind.DIVISION_BY_ZERO
        assert res.error.step_id == "z"


def test_invalid_inputs_and_graph_constraints() -> None:
    # Reject float, bool, NaN, Inf, >6 input decimal places, oversized magnitude
    for bad_val in (
        0.1,
        True,
        False,
        "NaN",
        "Infinity",
        "-inf",
        "1.1234567",
        "1000000001",
        "1+2",
        "",
        None,
    ):
        with pytest.raises(ValidationError):
            LiteralOperand(value=bad_val)  # type: ignore[arg-type]

    # Wrong arity for binary-exact operation
    with pytest.raises(ValidationError):
        CalculatorStep(
            step_id="bad-arity",
            operation=CalculatorOperation.DIVIDE,
            operands=(LiteralOperand(value=10), LiteralOperand(value=2), LiteralOperand(value=1)),
        )

    # Duplicate step_id, forward ref, self ref, unknown ref
    with pytest.raises(ValidationError):
        CalculatorRequest(
            request_id="dup",
            steps=(
                CalculatorStep(
                    step_id="a",
                    operation=CalculatorOperation.ADD,
                    operands=(LiteralOperand(value=1), LiteralOperand(value=1)),
                ),
                CalculatorStep(
                    step_id="a",
                    operation=CalculatorOperation.ADD,
                    operands=(LiteralOperand(value=1), LiteralOperand(value=1)),
                ),
            ),
        )

    with pytest.raises(ValidationError):
        CalculatorRequest(
            request_id="self-ref",
            steps=(
                CalculatorStep(
                    step_id="a",
                    operation=CalculatorOperation.ADD,
                    operands=(LiteralOperand(value=1), StepOperandRef(ref_step_id="a")),
                ),
            ),
        )

    with pytest.raises(ValidationError):
        CalculatorRequest(
            request_id="forward-ref",
            steps=(
                CalculatorStep(
                    step_id="a",
                    operation=CalculatorOperation.ADD,
                    operands=(LiteralOperand(value=1), StepOperandRef(ref_step_id="b")),
                ),
                CalculatorStep(
                    step_id="b",
                    operation=CalculatorOperation.ADD,
                    operands=(LiteralOperand(value=1), LiteralOperand(value=2)),
                ),
            ),
        )

    # CalculatorResult consistency invariants
    with pytest.raises(ValidationError):
        CalculatorResult(request_id="bad-res", ok=True, steps=(), final_value=None)


@pytest.mark.parametrize(
    "adversarial_payload",
    [
        None,
        "__import__('os').system('calc')",
        ["add", 1, 2],
        {"request_id": "adv", "expr": "__import__('os').system('dir')"},
        {
            "request_id": "adv-op",
            "steps": [
                {
                    "step_id": "x",
                    "operation": "eval",
                    "operands": [{"value": "1"}, {"value": "2"}],
                }
            ],
        },
        {
            "request_id": "adv-float",
            "steps": [
                {
                    "step_id": "x",
                    "operation": "add",
                    "operands": [{"value": 0.1}, {"value": 0.2}],
                }
            ],
        },
        {
            "request_id": "adv-extra",
            "steps": [
                {
                    "step_id": "x",
                    "operation": "add",
                    "operands": [{"value": "1"}, {"value": "2"}],
                    "shell": True,
                }
            ],
        },
        {
            "request_id": "adv-sci",
            "steps": [
                {
                    "step_id": "x",
                    "operation": "add",
                    "operands": [{"value": "1e500"}, {"value": "2"}],
                }
            ],
        },
    ],
)
def test_adversarial_payloads_rejected_safely_without_raising(
    adversarial_payload: object,
) -> None:
    res = safe_calculate(adversarial_payload)
    assert res.ok is False
    assert res.final_value is None
    assert res.error is not None
    assert res.error.kind == CalculatorErrorKind.INVALID_INPUT


def test_calculator_audit_regressions_context_isolation_overflow_and_huge_inputs() -> None:
    calc = DeterministicCalculator()

    # 1. Isolated Decimal context: polluted global prec/traps must not leak in or out
    with decimal.localcontext() as polluted:
        polluted.prec = 2
        polluted.traps[decimal.Inexact] = True
        polluted.traps[decimal.Rounded] = True
        res = calc.execute(
            CalculatorRequest(
                request_id="isolated-ctx",
                steps=(
                    CalculatorStep(
                        step_id="third",
                        operation=CalculatorOperation.DIVIDE,
                        operands=(LiteralOperand(value=10), LiteralOperand(value=3)),
                        decimal_places=2,
                    ),
                    CalculatorStep(
                        step_id="recombined",
                        operation=CalculatorOperation.MULTIPLY,
                        operands=(
                            StepOperandRef(ref_step_id="third"),
                            LiteralOperand(value=3),
                        ),
                        decimal_places=2,
                    ),
                ),
            )
        )
        assert decimal.getcontext().prec == 2
        assert res.ok is True
        # Step 1 quantized to 3.33; Step 2 consumes quantized 3.33 -> 9.99
        assert res.steps[0].formatted_value == "3.33"
        assert res.final_formatted == "9.99"

    # 2. Intermediate fold overflow masked by trailing zero still rejected
    res_fold = calc.execute(
        CalculatorRequest(
            request_id="fold-overflow",
            steps=(
                CalculatorStep(
                    step_id="mul",
                    operation=CalculatorOperation.MULTIPLY,
                    operands=(
                        LiteralOperand(value=500_000_000),
                        LiteralOperand(value=3),
                        LiteralOperand(value=0),
                    ),
                ),
            ),
        )
    )
    assert res_fold.ok is False
    assert res_fold.error is not None
    assert res_fold.error.kind == CalculatorErrorKind.VALUE_OUT_OF_BOUNDS

    # 3. Oversized integers (>64 bits) and oversized strings (>64 chars) rejected cleanly
    res_huge_int = safe_calculate(
        {
            "request_id": "huge-int",
            "steps": [
                {
                    "step_id": "s1",
                    "operation": "add",
                    "operands": [{"value": 10**5000}, {"value": 1}],
                }
            ],
        }
    )
    assert res_huge_int.ok is False
    assert res_huge_int.error is not None
    assert res_huge_int.error.kind == CalculatorErrorKind.INVALID_INPUT

    res_huge_str = safe_calculate(
        {
            "request_id": "huge-str",
            "steps": [
                {
                    "step_id": "s1",
                    "operation": "add",
                    "operands": [{"value": "9" * 100_000}, {"value": "1"}],
                }
            ],
        }
    )
    assert res_huge_str.ok is False
    assert res_huge_str.error is not None
    assert res_huge_str.error.kind == CalculatorErrorKind.INVALID_INPUT
