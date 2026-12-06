"""Typed Stage 3A routing contracts for Strategies A, B, and C."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Protocol, runtime_checkable

from pydantic import Field, StrictInt, field_validator, model_validator

from switchboard.config import SwitchboardConfig
from switchboard.contracts import ModelTier, RoutingStrategyId, StrictContractModel
from switchboard.planner.contracts import (
    MAX_STEP_ATTEMPTS,
    RoutingDecision,
    StepKind,
    WorkflowKind,
    is_llm_step_kind,
)

REQUIRED_LLM_STEP_KINDS: frozenset[StepKind] = frozenset(
    {
        StepKind.LLM_EXTRACT,
        StepKind.LLM_DRAFT,
        StepKind.LLM_QA,
        StepKind.LLM_SUMMARY,
    }
)


class RoutingContext(StrictContractModel):
    """Trusted step metadata exposed to a Stage 3A router (no labels or document text)."""

    run_id: str = Field(min_length=1, max_length=64)
    workflow_kind: WorkflowKind
    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    attempt_number: StrictInt = Field(default=1, ge=1, le=MAX_STEP_ATTEMPTS)
    prompt_token_estimate: StrictInt | None = Field(default=None, ge=0, le=32768)

    @field_validator("step_kind")
    @classmethod
    def _validate_llm_step_kind(cls, value: StepKind) -> StepKind:
        if not is_llm_step_kind(value):
            raise ValueError(
                f"deterministic tool step kind '{value.value}' must bypass model routing"
            )
        return value


class StaticRuleSpec(StrictContractModel):
    """Single predefined per-step-kind routing rule for Strategy C."""

    tier: ModelTier
    rule_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=256)


class StaticRoutingRuleSet(StrictContractModel):
    """Validated complete mapping from every LLM StepKind to a static target tier."""

    rules_by_step_kind: Mapping[StepKind, StaticRuleSpec]

    @model_validator(mode="after")
    def _validate_rule_coverage(self) -> StaticRoutingRuleSet:
        non_llm = sorted(
            kind.value for kind in self.rules_by_step_kind if not is_llm_step_kind(kind)
        )
        if non_llm:
            raise ValueError(
                f"static routing rules cannot target deterministic tool step kinds: {non_llm}"
            )
        missing = sorted(
            kind.value for kind in (REQUIRED_LLM_STEP_KINDS - set(self.rules_by_step_kind))
        )
        if missing:
            raise ValueError(f"static routing rules missing required LLM step kinds: {missing}")
        object.__setattr__(
            self,
            "rules_by_step_kind",
            MappingProxyType(dict(self.rules_by_step_kind)),
        )
        return self


@runtime_checkable
class StepRouter(Protocol):
    """Deterministic per-LLM-step model selection strategy."""

    @property
    def strategy_id(self) -> RoutingStrategyId:
        """Identifier of this routing strategy (A, B, or C)."""

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        """Select a target model tier and return an explicit auditable RoutingDecision."""


__all__ = [
    "REQUIRED_LLM_STEP_KINDS",
    "RoutingContext",
    "RoutingDecision",
    "RoutingStrategyId",
    "StaticRuleSpec",
    "StaticRoutingRuleSet",
    "StepRouter",
]
