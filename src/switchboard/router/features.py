"""Label-blind, bounded metadata shared by future step and request routers."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from pydantic import Field, StrictBool, StrictInt, model_validator

from switchboard.config import HARDWARE_VALIDATED_MAX_CTX
from switchboard.contracts import ModelTier, ResidencyRegime, StrictContractModel
from switchboard.planner.contracts import StepKind
from switchboard.router.contracts import RoutingBudget, RoutingContext


class StepComplexity(StrEnum):
    SIMPLE = "simple"
    COMPLEX = "complex"


DEFAULT_SCHEMA_FIELD_COUNTS: Mapping[StepKind, int] = MappingProxyType(
    {
        StepKind.LLM_EXTRACT: 2,
        StepKind.LLM_DRAFT: 3,
        StepKind.LLM_QA: 3,
        StepKind.LLM_SUMMARY: 3,
    }
)


def schema_field_count_for_step(step_kind: StepKind) -> int:
    """Return expected answerable JSON schema key count for a supported LLM step."""
    if step_kind not in DEFAULT_SCHEMA_FIELD_COUNTS:
        raise ValueError(f"no LLM output schema field count defined for {step_kind.value}")
    return DEFAULT_SCHEMA_FIELD_COUNTS[step_kind]


class RoutingFeatures(StrictContractModel):
    """Trusted metadata only. Unknown residency is None, never an empty observation."""

    step_kind: StepKind
    prompt_tokens: StrictInt = Field(ge=1, le=HARDWARE_VALIDATED_MAX_CTX)
    output_token_cap: StrictInt = Field(ge=1, le=256)
    evidence_count: StrictInt = Field(ge=0, le=32)
    schema_field_count: StrictInt = Field(ge=1, le=64)
    regime: ResidencyRegime
    resident_tiers: tuple[ModelTier, ...] | None
    budget: RoutingBudget
    escalation_allowed: StrictBool = False
    prompt_size_assumed: StrictBool = False

    @model_validator(mode="after")
    def _validate_features(self) -> RoutingFeatures:
        if self.step_kind not in {
            StepKind.LLM_EXTRACT,
            StepKind.LLM_DRAFT,
            StepKind.LLM_QA,
            StepKind.LLM_SUMMARY,
        }:
            raise ValueError("tools bypass model cost estimation")
        if self.prompt_tokens + self.output_token_cap + 64 > HARDWARE_VALIDATED_MAX_CTX:
            raise ValueError("prompt + output cap + template reserve exceeds measured context")
        if self.resident_tiers is not None:
            if len(set(self.resident_tiers)) != len(self.resident_tiers):
                raise ValueError("duplicate resident tiers")
            if self.regime == ResidencyRegime.SINGLE_MODEL and len(self.resident_tiers) > 1:
                raise ValueError("single-slot observation cannot contain two tiers")
        return self

    @property
    def complexity(self) -> StepComplexity:
        """Structural heuristic, fixed before broader calibration; not a learned score."""
        if (
            self.step_kind in {StepKind.LLM_DRAFT, StepKind.LLM_SUMMARY}
            or self.evidence_count > 1
            or self.schema_field_count > 4
        ):
            return StepComplexity.COMPLEX
        return StepComplexity.SIMPLE


def extract_routing_features(
    context: RoutingContext,
    *,
    output_token_cap: int,
    evidence_count: int,
    schema_field_count: int,
    regime: ResidencyRegime,
    resident_tiers: tuple[ModelTier, ...] | None,
    budget: RoutingBudget,
    escalation_allowed: bool = False,
) -> RoutingFeatures:
    """One extractor for E/F; accepts no task IDs, expected answers or labels.

    The context's run/step identifiers are deliberately discarded. A future F
    adapter must call this same function for each planned generation step.
    """
    return RoutingFeatures(
        step_kind=context.step_kind,
        prompt_tokens=(
            context.prompt_token_estimate
            if context.prompt_token_estimate is not None
            else HARDWARE_VALIDATED_MAX_CTX - output_token_cap - 64
        ),
        output_token_cap=output_token_cap,
        evidence_count=evidence_count,
        schema_field_count=schema_field_count,
        regime=regime,
        resident_tiers=resident_tiers,
        budget=budget,
        escalation_allowed=escalation_allowed,
        prompt_size_assumed=context.prompt_token_estimate is None,
    )


def extract_step_routing_features(
    context: RoutingContext,
    *,
    default_regime: ResidencyRegime,
    default_output_token_cap: int = 192,
    default_budget: RoutingBudget | None = None,
    default_escalation_allowed: bool = False,
) -> RoutingFeatures:
    """Shared E/F feature builder deriving bounded step features strictly from trusted context."""
    output_cap = (
        context.output_token_cap
        if context.output_token_cap is not None
        else default_output_token_cap
    )
    evidence_count = context.evidence_count if context.evidence_count is not None else 0
    schema_fields = (
        context.schema_field_count
        if context.schema_field_count is not None
        else schema_field_count_for_step(context.step_kind)
    )
    regime = context.regime if context.regime is not None else default_regime
    residents = context.resident_tiers if context.residency_observed else None
    budget = (
        context.budget
        or default_budget
        or RoutingBudget(
            remaining_attempts=1,
            remaining_escalations=0,
            remaining_latency_ms=120_000.0,
        )
    )
    escalation_allowed = (
        context.escalation_allowed
        if context.escalation_allowed is not None
        else default_escalation_allowed
    )
    return extract_routing_features(
        context,
        output_token_cap=output_cap,
        evidence_count=evidence_count,
        schema_field_count=schema_fields,
        regime=regime,
        resident_tiers=residents,
        budget=budget,
        escalation_allowed=escalation_allowed,
    )


__all__ = [
    "DEFAULT_SCHEMA_FIELD_COUNTS",
    "RoutingBudget",
    "RoutingFeatures",
    "StepComplexity",
    "extract_routing_features",
    "extract_step_routing_features",
    "schema_field_count_for_step",
]
