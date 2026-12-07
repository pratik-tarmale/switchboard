"""Label-blind, bounded metadata shared by future step and request routers."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field, StrictBool, StrictFloat, StrictInt, model_validator

from switchboard.config import HARDWARE_VALIDATED_MAX_CTX
from switchboard.contracts import ModelTier, ResidencyRegime, StrictContractModel
from switchboard.planner.contracts import StepKind
from switchboard.router.contracts import RoutingContext


class StepComplexity(StrEnum):
    SIMPLE = "simple"
    COMPLEX = "complex"


class RoutingBudget(StrictContractModel):
    """Available budget includes this step; reserves protect later deterministic work."""

    remaining_attempts: StrictInt = Field(ge=0, le=42)
    remaining_escalations: StrictInt = Field(ge=0, le=6)
    remaining_latency_ms: StrictFloat = Field(ge=0, le=3_600_000)
    reserved_attempts: StrictInt = Field(default=0, ge=0, le=6)
    reserved_latency_ms: StrictFloat = Field(default=0.0, ge=0, le=3_600_000)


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
