"""Typed Stage 3A routing contracts for Strategies A, B, and C."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Protocol, runtime_checkable

from pydantic import Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator

from switchboard.config import HARDWARE_VALIDATED_MAX_CTX, SwitchboardConfig
from switchboard.contracts import ModelTier, ResidencyRegime, RoutingStrategyId, StrictContractModel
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

ESCALATION_ELIGIBLE_CATEGORIES: frozenset[str] = frozenset(
    {
        "schema_error",
        "citation_error",
        "factual_support_error",
        "arithmetic_mismatch",
    }
)


class RoutingBudget(StrictContractModel):
    """Available budget includes this step; reserves protect later deterministic work."""

    remaining_attempts: StrictInt = Field(ge=0, le=42)
    remaining_escalations: StrictInt = Field(ge=0, le=6)
    remaining_latency_ms: StrictFloat = Field(ge=0, le=3_600_000)
    reserved_attempts: StrictInt = Field(default=0, ge=0, le=6)
    reserved_latency_ms: StrictFloat = Field(default=0.0, ge=0, le=3_600_000)


class RoutingContext(StrictContractModel):
    """Trusted step metadata exposed to Stage 3A-4B routers (no labels or document text)."""

    run_id: str = Field(min_length=1, max_length=64)
    workflow_kind: WorkflowKind
    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    attempt_number: StrictInt = Field(default=1, ge=1, le=MAX_STEP_ATTEMPTS)
    prompt_token_estimate: StrictInt | None = Field(
        default=None, ge=1, le=HARDWARE_VALIDATED_MAX_CTX
    )
    escalated_from_tier: ModelTier | None = None
    previous_validation_failure_category: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
    )
    output_token_cap: StrictInt | None = Field(default=None, ge=1, le=256)
    evidence_count: StrictInt | None = Field(default=None, ge=0, le=32)
    schema_field_count: StrictInt | None = Field(default=None, ge=1, le=64)
    regime: ResidencyRegime | None = None
    resident_tiers: tuple[ModelTier, ...] | None = None
    residency_observed: StrictBool = False
    budget: RoutingBudget | None = None
    escalation_allowed: StrictBool | None = None

    @field_validator("step_kind")
    @classmethod
    def _validate_llm_step_kind(cls, value: StepKind) -> StepKind:
        if not is_llm_step_kind(value):
            raise ValueError(
                f"deterministic tool step kind '{value.value}' must bypass model routing"
            )
        return value

    @model_validator(mode="after")
    def _validate_escalation_context(self) -> RoutingContext:
        if self.attempt_number == 1:
            if (
                self.escalated_from_tier is not None
                or self.previous_validation_failure_category is not None
            ):
                raise ValueError("attempt 1 cannot carry escalation context")
        elif (
            self.previous_validation_failure_category is not None
            and self.previous_validation_failure_category not in ESCALATION_ELIGIBLE_CATEGORIES
        ):
            raise ValueError(
                f"category '{self.previous_validation_failure_category}' is not eligible for "
                "cascade escalation"
            )
        if not self.residency_observed and self.resident_tiers is not None:
            raise ValueError("resident_tiers cannot be supplied when residency_observed=False")
        if self.resident_tiers is not None:
            if len(set(self.resident_tiers)) != len(self.resident_tiers):
                raise ValueError("duplicate resident tiers")
            if self.regime == ResidencyRegime.SINGLE_MODEL and len(self.resident_tiers) > 1:
                raise ValueError("single-slot observation cannot contain two tiers")
        return self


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
        """Identifier of this routing strategy (A, B, C, or D)."""

    @property
    def allows_cascade_escalation(self) -> bool:
        """Whether validation failures may escalate once from SMALL to LARGE."""

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        """Select a target model tier and return an explicit auditable RoutingDecision."""


__all__ = [
    "ESCALATION_ELIGIBLE_CATEGORIES",
    "REQUIRED_LLM_STEP_KINDS",
    "RoutingBudget",
    "RoutingContext",
    "RoutingDecision",
    "RoutingStrategyId",
    "StaticRuleSpec",
    "StaticRoutingRuleSet",
    "StepRouter",
]
