"""Stage 3A routing strategy implementations: A (all-small), B (all-large), C (static rules)."""

from __future__ import annotations

from time import perf_counter_ns

from switchboard.config import SwitchboardConfig
from switchboard.contracts import ModelTier, RoutingStrategyId
from switchboard.planner.contracts import RoutingDecision, StepKind
from switchboard.router.contracts import (
    RoutingContext,
    StaticRoutingRuleSet,
    StaticRuleSpec,
    StepRouter,
)

DEFAULT_STATIC_STEP_RULES = StaticRoutingRuleSet(
    rules_by_step_kind={
        StepKind.LLM_EXTRACT: StaticRuleSpec(
            tier=ModelTier.SMALL,
            rule_id="static_w1_extract_small",
            reason=(
                "Spec Section 4/5 static rule: W1 threshold extraction uses SMALL tier "
                "for structured JSON extraction from retrieved policy clauses."
            ),
        ),
        StepKind.LLM_DRAFT: StaticRuleSpec(
            tier=ModelTier.LARGE,
            rule_id="static_w1_draft_large",
            reason=(
                "Spec Section 4/5 static rule: W1 policy letter drafting uses LARGE tier "
                "for arithmetic fidelity and prose synthesis."
            ),
        ),
        StepKind.LLM_QA: StaticRuleSpec(
            tier=ModelTier.SMALL,
            rule_id="static_w2_qa_small",
            reason=(
                "Spec Section 4/5 static rule: W2 grounded Q&A uses SMALL tier "
                "for extractive short factual answers."
            ),
        ),
        StepKind.LLM_SUMMARY: StaticRuleSpec(
            tier=ModelTier.LARGE,
            rule_id="static_w2_summary_large",
            reason=(
                "Spec Section 4/5 static rule: W2 structured summary synthesis uses LARGE tier "
                "for multi-passage schema integration."
            ),
        ),
    }
)


def _record_decision(
    *,
    start_ns: int,
    strategy_id: RoutingStrategyId,
    context: RoutingContext,
    config: SwitchboardConfig,
    tier: ModelTier,
    rule_id: str,
    reason: str,
) -> RoutingDecision:
    model = config.model_for_tier(tier)
    elapsed_ns = max(1, perf_counter_ns() - start_ns)
    return RoutingDecision(
        strategy_id=strategy_id,
        step_id=context.step_id,
        step_kind=context.step_kind,
        selected_tier=tier,
        selected_model_tag=model.tag,
        rule_id=rule_id,
        reason=reason,
        routing_wall_ns=elapsed_ns,
    )


class FixedSmallRouter:
    """Strategy A: routes every LLM step unconditionally to the SMALL tier."""

    @property
    def strategy_id(self) -> RoutingStrategyId:
        return RoutingStrategyId.A

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        start_ns = perf_counter_ns()
        return _record_decision(
            start_ns=start_ns,
            strategy_id=RoutingStrategyId.A,
            context=context,
            config=config,
            tier=ModelTier.SMALL,
            rule_id="strategy_a_fixed_small",
            reason="Strategy A: fixed SMALL tier selected for all LLM generation steps.",
        )


class FixedLargeRouter:
    """Strategy B: routes every LLM step unconditionally to the LARGE tier."""

    @property
    def strategy_id(self) -> RoutingStrategyId:
        return RoutingStrategyId.B

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        start_ns = perf_counter_ns()
        return _record_decision(
            start_ns=start_ns,
            strategy_id=RoutingStrategyId.B,
            context=context,
            config=config,
            tier=ModelTier.LARGE,
            rule_id="strategy_b_fixed_large",
            reason="Strategy B: fixed LARGE tier selected for all LLM generation steps.",
        )


class StaticRuleRouter:
    """Strategy C: static per-step-kind model selection using predefined rules."""

    def __init__(self, rule_set: StaticRoutingRuleSet = DEFAULT_STATIC_STEP_RULES) -> None:
        if not isinstance(rule_set, StaticRoutingRuleSet):
            raise TypeError("rule_set must be a validated StaticRoutingRuleSet")
        self._rule_set = rule_set

    @property
    def strategy_id(self) -> RoutingStrategyId:
        return RoutingStrategyId.C

    @property
    def rule_set(self) -> StaticRoutingRuleSet:
        return self._rule_set

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        start_ns = perf_counter_ns()
        rule = self._rule_set.rules_by_step_kind[context.step_kind]
        return _record_decision(
            start_ns=start_ns,
            strategy_id=RoutingStrategyId.C,
            context=context,
            config=config,
            tier=rule.tier,
            rule_id=rule.rule_id,
            reason=rule.reason,
        )


def build_router(
    strategy_id: RoutingStrategyId,
    *,
    static_rules: StaticRoutingRuleSet | None = None,
) -> StepRouter:
    """Instantiate a Stage 3A router (A, B, or C) with strict configuration validation."""
    if strategy_id in (RoutingStrategyId.A, RoutingStrategyId.B) and static_rules is not None:
        raise ValueError(
            f"Strategy {strategy_id.value} uses a fixed tier and cannot accept static_rules"
        )
    if strategy_id == RoutingStrategyId.A:
        return FixedSmallRouter()
    if strategy_id == RoutingStrategyId.B:
        return FixedLargeRouter()
    if strategy_id == RoutingStrategyId.C:
        return StaticRuleRouter(rule_set=static_rules or DEFAULT_STATIC_STEP_RULES)
    raise ValueError(f"Unsupported Stage 3A routing strategy: {strategy_id!r}")


__all__ = [
    "DEFAULT_STATIC_STEP_RULES",
    "FixedLargeRouter",
    "FixedSmallRouter",
    "StaticRuleRouter",
    "build_router",
]
