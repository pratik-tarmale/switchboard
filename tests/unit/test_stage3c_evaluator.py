"""Offline regressions for the post-run development evaluator."""

from decimal import Decimal

import pytest
from bench.runner.run_stage3c_live_eval import _check_post_run_correctness


@pytest.mark.parametrize("number", ["30", "30.00", "100", "0", "-2.50"])
def test_decimal_values_not_normalized_strings(number: str) -> None:
    task = {"workflow": "W2", "expected_numbers": (number,)}
    summary = {
        "terminal_outcome": "ANSWER",
        "answer": f"The limit is {number} units.",
        "verified_citations": ["policy:1"],
        "key_points": ["Limit documented"],
    }
    assert _check_post_run_correctness(task, summary)[0]
    assert Decimal("30").normalize() == Decimal("30.00")
    assert str(Decimal("30").normalize()) == "3E+1"


@pytest.mark.parametrize(
    "change",
    [
        {"answer": "Limit is 3 units."},
        {"verified_citations": []},
        {"key_points": []},
        {"terminal_outcome": "FAILED"},
    ],
)
def test_correctness_requires_numbers_citations_summary_and_answer(
    change: dict[str, object],
) -> None:
    summary = {
        "terminal_outcome": "ANSWER",
        "answer": "Limit is 30 units.",
        "verified_citations": ["policy:1"],
        "key_points": ["Limit documented"],
    }
    summary.update(change)
    assert not _check_post_run_correctness(
        {"workflow": "W2", "expected_numbers": ("30",)}, summary
    )[0]


def test_w1_exact_amounts_remain_strict() -> None:
    task = {"workflow": "W1", "expected_amount": "55.00"}
    summary = {
        "terminal_outcome": "ANSWER",
        "calculated_amount": "55.00",
        "draft_final_amount": "55.00",
    }
    assert _check_post_run_correctness(task, summary)[0]
    summary["draft_final_amount"] = "550.00"
    assert not _check_post_run_correctness(task, summary)[0]
