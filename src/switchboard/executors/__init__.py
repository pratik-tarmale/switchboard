"""Executor abstractions, deterministic mock, and Ollama executor for Switchboard v3."""

from switchboard.executors.base import InferenceExecutor
from switchboard.executors.mock import MockExecutor, MockResponseSpec, MockScenario
from switchboard.executors.ollama import OllamaExecutor

__all__ = [
    "InferenceExecutor",
    "MockExecutor",
    "MockResponseSpec",
    "MockScenario",
    "OllamaExecutor",
]
