"""Pytest configuration ensuring opt-in live Ollama tests stay skipped offline."""

from __future__ import annotations

import os

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--run-live",
        action="store_true",
        default=False,
        help="Run opt-in tests that execute against a live local Ollama server.",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    run_live = bool(config.getoption("--run-live")) or os.environ.get("SWITCHBOARD_RUN_LIVE") == "1"
    if run_live:
        return
    skip_live = pytest.mark.skip(
        reason=(
            "opt-in live Ollama test skipped by default (pass --run-live or SWITCHBOARD_RUN_LIVE=1)"
        )
    )
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)
