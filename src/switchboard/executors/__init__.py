"""Executor abstractions, mock/live executors, and deterministic calculator."""

from switchboard.executors.base import InferenceExecutor
from switchboard.executors.calculator import (
    CalculatorError,
    CalculatorErrorKind,
    CalculatorOperation,
    CalculatorRequest,
    CalculatorResult,
    CalculatorStep,
    CalculatorStepOutput,
    DeterministicCalculator,
    LiteralOperand,
    RoundingMode,
    StepOperandRef,
    safe_calculate,
)
from switchboard.executors.mock import MockExecutor, MockResponseSpec, MockScenario
from switchboard.executors.ollama import OllamaExecutor

__all__ = [
    "CalculatorError",
    "CalculatorErrorKind",
    "CalculatorOperation",
    "CalculatorRequest",
    "CalculatorResult",
    "CalculatorStep",
    "CalculatorStepOutput",
    "DeterministicCalculator",
    "InferenceExecutor",
    "LiteralOperand",
    "MockExecutor",
    "MockResponseSpec",
    "MockScenario",
    "OllamaExecutor",
    "RoundingMode",
    "StepOperandRef",
    "safe_calculate",
]
