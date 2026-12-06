"""Switchboard v3 Stage 3A routing contracts and Strategies A, B, and C."""

from switchboard.router.contracts import (
    ESCALATION_ELIGIBLE_CATEGORIES,
    REQUIRED_LLM_STEP_KINDS,
    RoutingContext,
    RoutingDecision,
    RoutingStrategyId,
    StaticRoutingRuleSet,
    StaticRuleSpec,
    StepRouter,
)
from switchboard.router.strategies import (
    DEFAULT_STATIC_STEP_RULES,
    CascadeRouter,
    FixedLargeRouter,
    FixedSmallRouter,
    StaticRuleRouter,
    build_router,
)

__all__ = [
    "CascadeRouter",
    "DEFAULT_STATIC_STEP_RULES",
    "ESCALATION_ELIGIBLE_CATEGORIES",
    "FixedLargeRouter",
    "FixedSmallRouter",
    "REQUIRED_LLM_STEP_KINDS",
    "RoutingContext",
    "RoutingDecision",
    "RoutingStrategyId",
    "StaticRuleRouter",
    "StaticRuleSpec",
    "StaticRoutingRuleSet",
    "StepRouter",
    "build_router",
]
