"""Stage 3A routing strategy implementations: A (all-small), B (all-large), C (static rules)."""

from __future__ import annotations

from collections.abc import Sequence
from time import perf_counter_ns

from switchboard.config import SwitchboardConfig
from switchboard.contracts import (
    ModelTier,
    ResidencyRegime,
    ResidencyStatus,
    RoutingStrategyId,
    StrictContractModel,
    TaskTerminalOutcome,
)
from switchboard.executors.base import InferenceExecutor
from switchboard.planner.contracts import MAX_WORKFLOW_STEPS, RoutingDecision, StepKind
from switchboard.router.contracts import (
    ESCALATION_ELIGIBLE_CATEGORIES,
    RoutingBudget,
    RoutingContext,
    StaticRoutingRuleSet,
    StaticRuleSpec,
    StepRouter,
)
from switchboard.router.cost_model import (
    AdaptiveCostModel,
    CostSelection,
    RecoveryPolicyMode,
    RequestCostSelection,
    stage0_p1_timings,
)
from switchboard.router.features import extract_step_routing_features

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

    @property
    def allows_cascade_escalation(self) -> bool:
        return False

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

    @property
    def allows_cascade_escalation(self) -> bool:
        return False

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
    def allows_cascade_escalation(self) -> bool:
        return False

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


class CascadeRouter:
    """Strategy D: SMALL model first, single LARGE escalation on approved validation failures."""

    def __init__(self, *, max_escalations: int = MAX_WORKFLOW_STEPS) -> None:
        if (
            isinstance(max_escalations, bool)
            or max_escalations < 0
            or max_escalations > MAX_WORKFLOW_STEPS
        ):
            raise ValueError(
                f"max_escalations must be an integer in [0, {MAX_WORKFLOW_STEPS}], "
                f"got {max_escalations!r}"
            )
        self._max_escalations = max_escalations

    @property
    def strategy_id(self) -> RoutingStrategyId:
        return RoutingStrategyId.D

    @property
    def allows_cascade_escalation(self) -> bool:
        return True

    @property
    def max_escalations(self) -> int:
        return self._max_escalations

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        start_ns = perf_counter_ns()
        if context.attempt_number == 1:
            return _record_decision(
                start_ns=start_ns,
                strategy_id=RoutingStrategyId.D,
                context=context,
                config=config,
                tier=ModelTier.SMALL,
                rule_id="strategy_d_cascade_initial_small",
                reason="Strategy D cascade attempt 1: selecting SMALL tier first.",
            )
        if context.attempt_number == 2:
            if context.escalated_from_tier != ModelTier.SMALL:
                raise ValueError(
                    "Strategy D attempt 2 requires escalated_from_tier=ModelTier.SMALL"
                )
            cat = context.previous_validation_failure_category
            if cat is not None and cat not in ESCALATION_ELIGIBLE_CATEGORIES:
                raise ValueError(f"Strategy D cannot escalate validation category {cat!r}")
            cat_label = cat or "validation_failed"
            return _record_decision(
                start_ns=start_ns,
                strategy_id=RoutingStrategyId.D,
                context=context,
                config=config,
                tier=ModelTier.LARGE,
                rule_id="strategy_d_cascade_escalate_large",
                reason=(
                    f"Strategy D cascade escalation attempt 2: escalating SMALL -> LARGE "
                    f"after specification-approved validation failure ({cat_label})."
                ),
            )
        raise ValueError(
            "Strategy D permits at most 2 attempts per step (1 initial SMALL + 1 LARGE escalation)"
        )


def _fallback_blocked_by_budget(
    policy: object,
    large_budget_eligible: bool,
    calibrated_large: bool,
) -> bool:
    from switchboard.router.cost_model import CostPolicy

    if not isinstance(policy, CostPolicy):
        return False
    allows_fb = policy.recovery_mode in (
        RecoveryPolicyMode.STRICT_OR_LARGE_FALLBACK,
        RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
    )
    return (
        allows_fb
        and (not policy.require_calibration_for_fallback or calibrated_large)
        and not large_budget_eligible
    )


def _classify_adaptive_halt(
    *,
    strategy_label: str,
    scope_desc: str,
    missing_latency: bool,
    any_quality_ok: bool,
    fallback_blocked_by_budget: bool = False,
    reason: str,
) -> tuple[TaskTerminalOutcome, str]:
    if missing_latency or any_quality_ok or fallback_blocked_by_budget:
        return (
            TaskTerminalOutcome.FAILED,
            f"{strategy_label} halted for {scope_desc}: "
            f"budget or timing calibration insufficient ({reason})",
        )
    return (
        TaskTerminalOutcome.ABSTAIN,
        f"{strategy_label} conservative abstention for {scope_desc}: "
        f"insufficient calibrated quality evidence ({reason})",
    )


class AdaptiveRoutingEvaluation(StrictContractModel):
    """Structured Strategy E routing outcome preserving cost breakdowns on select or halt."""

    decision: RoutingDecision | None
    cost_selection: CostSelection
    halt_outcome: TaskTerminalOutcome | None = None
    halt_reason: str | None = None
    routing_wall_ns: int


def observe_approved_residency(
    executor: InferenceExecutor,
    config: SwitchboardConfig,
) -> tuple[tuple[ModelTier, ...] | None, bool, int]:
    """Observe approved Switchboard residency without modifying Ollama state.

    Returns ``(resident_tiers, residency_observed, probe_ns)``. Unknown, failed, or
    inconsistent P1-A observations return ``(None, False, probe_ns)`` conservatively.
    """
    t0_ns = perf_counter_ns()
    try:
        obs = executor.observe_residency(config.small_model)
    except Exception:
        return None, False, max(1, perf_counter_ns() - t0_ns)
    probe_ns = max(1, perf_counter_ns() - t0_ns)
    if obs.status == ResidencyStatus.UNKNOWN:
        return None, False, probe_ns

    resident_names = {m.name for m in obs.resident_models}
    tiers: list[ModelTier] = []
    if config.small_model.tag in resident_names:
        tiers.append(ModelTier.SMALL)
    if config.large_model.tag in resident_names:
        tiers.append(ModelTier.LARGE)

    if config.residency_regime == ResidencyRegime.SINGLE_MODEL and len(tiers) > 1:
        return None, False, probe_ns
    return tuple(tiers), True, probe_ns


class AdaptiveStepRouter:
    """Strategy E: residency-aware, quality-thresholded, cost-minimizing step router."""

    def __init__(
        self,
        *,
        cost_model: AdaptiveCostModel | None = None,
        max_escalations: int = MAX_WORKFLOW_STEPS,
        allow_escalation: bool = True,
        default_output_token_cap: int = 192,
    ) -> None:
        if (
            isinstance(max_escalations, bool)
            or max_escalations < 0
            or max_escalations > MAX_WORKFLOW_STEPS
        ):
            raise ValueError(
                f"max_escalations must be an integer in [0, {MAX_WORKFLOW_STEPS}], "
                f"got {max_escalations!r}"
            )
        if isinstance(default_output_token_cap, bool) or not 1 <= default_output_token_cap <= 256:
            raise ValueError("default_output_token_cap must be an integer in [1, 256]")
        self._cost_model = cost_model or AdaptiveCostModel(timings=stage0_p1_timings(), quality=())
        self._max_escalations = max_escalations
        self._allow_escalation = bool(allow_escalation)
        self._default_output_token_cap = default_output_token_cap

    @property
    def strategy_id(self) -> RoutingStrategyId:
        return RoutingStrategyId.E

    @property
    def allows_cascade_escalation(self) -> bool:
        return self._allow_escalation and self._max_escalations > 0

    @property
    def max_escalations(self) -> int:
        return self._max_escalations

    @property
    def cost_model(self) -> AdaptiveCostModel:
        return self._cost_model

    def evaluate_step(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> AdaptiveRoutingEvaluation:
        """Evaluate step features via shared Stage 4A cost model and return explicit decision."""
        start_ns = perf_counter_ns()
        if context.attempt_number == 1:
            features = extract_step_routing_features(
                context,
                default_regime=config.residency_regime,
                default_output_token_cap=self._default_output_token_cap,
                default_escalation_allowed=self.allows_cascade_escalation,
            )
            selection = self._cost_model.select(features)
            if selection.selected_tier is None:
                missing_latency = any(e.expected_latency_ms is None for e in selection.estimates)
                any_quality_ok = any(e.quality_eligible for e in selection.estimates)
                large_est = next(
                    (e for e in selection.estimates if e.tier == ModelTier.LARGE), None
                )
                fallback_blocked_by_budget = _fallback_blocked_by_budget(
                    self._cost_model.policy,
                    large_budget_eligible=large_est.budget_eligible if large_est else False,
                    calibrated_large=any(e.success.task_count >= 1 for e in selection.estimates),
                )
                halt_outcome, halt_reason = _classify_adaptive_halt(
                    strategy_label="Strategy E",
                    scope_desc=f"step '{context.step_id}'",
                    missing_latency=missing_latency,
                    any_quality_ok=any_quality_ok,
                    fallback_blocked_by_budget=fallback_blocked_by_budget,
                    reason=selection.reason,
                )
                return AdaptiveRoutingEvaluation(
                    decision=None,
                    cost_selection=selection,
                    halt_outcome=halt_outcome,
                    halt_reason=halt_reason,
                    routing_wall_ns=max(1, perf_counter_ns() - start_ns),
                )

            chosen = next(e for e in selection.estimates if e.tier == selection.selected_tier)
            res_desc = (
                "unknown"
                if features.resident_tiers is None
                else ",".join(t.value for t in features.resident_tiers) or "empty"
            )
            q_score = (
                chosen.quality_score if chosen.quality_score is not None else chosen.success.lower
            )
            reason = (
                f"Strategy E chose {chosen.tier.value}: "
                f"exp={chosen.expected_latency_ms:.1f}ms, "
                f"budget={chosen.budget_latency_ms:.1f}ms, "
                f"q_sc={q_score:.3f}, "
                f"q_lb={chosen.success.lower:.3f}, "
                f"res={res_desc}, "
                f"esc={chosen.escalation_enabled}, "
                f"fb={selection.used_fallback}."
            )[:256]
            rule_id = (
                "strategy_e_recovery_fallback_large"
                if selection.used_fallback
                else f"strategy_e_cost_{chosen.tier.value}"
            )
            decision = _record_decision(
                start_ns=start_ns,
                strategy_id=RoutingStrategyId.E,
                context=context,
                config=config,
                tier=chosen.tier,
                rule_id=rule_id,
                reason=reason,
            )
            return AdaptiveRoutingEvaluation(
                decision=decision,
                cost_selection=selection,
                routing_wall_ns=decision.routing_wall_ns,
            )

        if context.attempt_number == 2:
            if not self.allows_cascade_escalation:
                raise ValueError("Strategy E escalation is disabled")
            if context.escalated_from_tier != ModelTier.SMALL:
                raise ValueError(
                    "Strategy E attempt 2 requires escalated_from_tier=ModelTier.SMALL"
                )
            cat = context.previous_validation_failure_category
            if cat is not None and cat not in ESCALATION_ELIGIBLE_CATEGORIES:
                raise ValueError(f"Strategy E cannot escalate validation category {cat!r}")

            features = extract_step_routing_features(
                context,
                default_regime=config.residency_regime,
                default_output_token_cap=self._default_output_token_cap,
                default_escalation_allowed=False,
            )
            large_est = self._cost_model.estimate(features, ModelTier.LARGE)
            selection = CostSelection(
                selected_tier=(
                    ModelTier.LARGE
                    if large_est.budget_eligible and large_est.expected_latency_ms is not None
                    else None
                ),
                estimates=(large_est,),
                reason=(
                    "Strategy E cascade escalation to LARGE verified within remaining budget."
                    if large_est.budget_eligible and large_est.expected_latency_ms is not None
                    else "Strategy E cascade halted: LARGE escalation exceeds remaining budget."
                ),
            )
            if selection.selected_tier is None:
                return AdaptiveRoutingEvaluation(
                    decision=None,
                    cost_selection=selection,
                    halt_outcome=TaskTerminalOutcome.FAILED,
                    halt_reason=(
                        f"Strategy E cascade halted for step '{context.step_id}': "
                        "LARGE escalation exceeds remaining budget or missing timing calibration."
                    ),
                    routing_wall_ns=max(1, perf_counter_ns() - start_ns),
                )

            cat_label = cat or "validation_failed"
            reason = (
                f"Strategy E escalated SMALL -> LARGE ({cat_label}): "
                f"exp={large_est.expected_latency_ms:.1f}ms, "
                f"budget={large_est.budget_latency_ms:.1f}ms."
            )[:256]
            decision = _record_decision(
                start_ns=start_ns,
                strategy_id=RoutingStrategyId.E,
                context=context,
                config=config,
                tier=ModelTier.LARGE,
                rule_id="strategy_e_cascade_escalate_large",
                reason=reason,
            )
            return AdaptiveRoutingEvaluation(
                decision=decision,
                cost_selection=selection,
                routing_wall_ns=decision.routing_wall_ns,
            )

        raise ValueError(
            "Strategy E permits at most 2 attempts per step (1 initial + 1 LARGE escalation)"
        )

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        """Select model via cost model or raise ValueError if no tier qualifies."""
        evaluation = self.evaluate_step(context, config)
        if evaluation.decision is None:
            raise ValueError(evaluation.halt_reason or "Strategy E declined all candidate tiers")
        return evaluation.decision


class AdaptiveRequestEvaluation(StrictContractModel):
    """Structured Strategy F request-level outcome preserving plan estimates on select or halt."""

    selected_tier: ModelTier | None
    decision: RoutingDecision | None
    cost_selection: RequestCostSelection
    halt_outcome: TaskTerminalOutcome | None = None
    halt_reason: str | None = None
    routing_wall_ns: int


class AdaptiveRequestRouter:
    """Strategy F: residency-aware, quality-thresholded, single-tier request router (D1)."""

    def __init__(
        self,
        *,
        cost_model: AdaptiveCostModel | None = None,
        default_output_token_cap: int = 192,
    ) -> None:
        if isinstance(default_output_token_cap, bool) or not 1 <= default_output_token_cap <= 256:
            raise ValueError("default_output_token_cap must be an integer in [1, 256]")
        self._cost_model = cost_model or AdaptiveCostModel(timings=stage0_p1_timings(), quality=())
        self._default_output_token_cap = default_output_token_cap

    @property
    def strategy_id(self) -> RoutingStrategyId:
        return RoutingStrategyId.F

    @property
    def allows_cascade_escalation(self) -> bool:
        return False

    @property
    def cost_model(self) -> AdaptiveCostModel:
        return self._cost_model

    def evaluate_request(
        self,
        contexts: Sequence[RoutingContext],
        config: SwitchboardConfig,
    ) -> AdaptiveRequestEvaluation:
        """Evaluate all mandatory LLM steps jointly and choose one tier for the request."""
        start_ns = perf_counter_ns()
        if not 1 <= len(contexts) <= MAX_WORKFLOW_STEPS:
            raise ValueError(f"Strategy F requires 1..{MAX_WORKFLOW_STEPS} LLM step contexts")
        if any(ctx.attempt_number != 1 for ctx in contexts):
            raise ValueError("Strategy F request evaluation permits attempt_number=1 only")

        default_budget = RoutingBudget(
            remaining_attempts=len(contexts),
            remaining_escalations=0,
            remaining_latency_ms=120_000.0,
        )
        features = tuple(
            extract_step_routing_features(
                ctx,
                default_regime=config.residency_regime,
                default_output_token_cap=self._default_output_token_cap,
                default_budget=default_budget,
                default_escalation_allowed=False,
            )
            for ctx in contexts
        )
        selection = self._cost_model.select_request(features)
        estimates = selection.estimates
        chosen = (
            next(e for e in estimates if e.tier == selection.selected_tier)
            if selection.selected_tier is not None
            else None
        )
        first_ctx = contexts[0]
        if chosen is None:
            missing_latency = any(e.expected_latency_ms is None for e in estimates)
            any_quality_ok = any(e.quality_eligible for e in estimates)
            large_est = next((e for e in estimates if e.tier == ModelTier.LARGE), None)
            fallback_blocked_by_budget = _fallback_blocked_by_budget(
                self._cost_model.policy,
                large_budget_eligible=large_est.budget_eligible if large_est else False,
                calibrated_large=(
                    all(
                        any(tier_est.steps[idx].success.task_count >= 1 for tier_est in estimates)
                        for idx in range(len(large_est.steps))
                    )
                    if large_est
                    else False
                ),
            )
            halt_outcome, halt_reason = _classify_adaptive_halt(
                strategy_label="Strategy F",
                scope_desc=f"workflow '{first_ctx.workflow_kind.value}'",
                missing_latency=missing_latency,
                any_quality_ok=any_quality_ok,
                fallback_blocked_by_budget=fallback_blocked_by_budget,
                reason=selection.reason,
            )
            return AdaptiveRequestEvaluation(
                selected_tier=None,
                decision=None,
                cost_selection=selection,
                halt_outcome=halt_outcome,
                halt_reason=halt_reason,
                routing_wall_ns=max(1, perf_counter_ns() - start_ns),
            )

        res_tiers = features[0].resident_tiers
        res_desc = (
            "unknown" if res_tiers is None else ",".join(t.value for t in res_tiers) or "empty"
        )
        q_score = chosen.quality_score if chosen.quality_score is not None else chosen.success_lower
        reason = (
            f"Strategy F chose {chosen.tier.value} for {len(features)} steps: "
            f"exp={chosen.expected_latency_ms:.1f}ms, "
            f"budget={chosen.budget_latency_ms:.1f}ms, "
            f"q_sc={q_score:.3f}, "
            f"q_lb={chosen.success_lower:.3f}, "
            f"res={res_desc}, "
            f"fb={selection.used_fallback}."
        )[:256]
        rule_id = (
            "strategy_f_recovery_fallback_large"
            if selection.used_fallback
            else f"strategy_f_request_{chosen.tier.value}"
        )
        decision = _record_decision(
            start_ns=start_ns,
            strategy_id=RoutingStrategyId.F,
            context=first_ctx,
            config=config,
            tier=chosen.tier,
            rule_id=rule_id,
            reason=reason,
        )
        return AdaptiveRequestEvaluation(
            selected_tier=chosen.tier,
            decision=decision,
            cost_selection=selection,
            routing_wall_ns=decision.routing_wall_ns,
        )

    def select_cached_step(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
        *,
        tier: ModelTier,
    ) -> RoutingDecision:
        """Record deterministic reuse of the request-selected tier for downstream LLM steps."""
        start_ns = perf_counter_ns()
        if context.attempt_number != 1:
            raise ValueError("Strategy F forbids multi-attempt escalation")
        return _record_decision(
            start_ns=start_ns,
            strategy_id=RoutingStrategyId.F,
            context=context,
            config=config,
            tier=tier,
            rule_id=f"strategy_f_request_reuse_{tier.value}",
            reason=(
                f"Strategy F reusing request-selected {tier.value} tier for "
                f"step '{context.step_id}'."
            )[:256],
        )

    def select_model(
        self,
        context: RoutingContext,
        config: SwitchboardConfig,
    ) -> RoutingDecision:
        """Evaluate a single-step request plan or raise ValueError if no tier qualifies."""
        evaluation = self.evaluate_request((context,), config)
        if evaluation.decision is None:
            raise ValueError(evaluation.halt_reason or "Strategy F declined all candidate tiers")
        return evaluation.decision


def build_router(
    strategy_id: RoutingStrategyId,
    *,
    static_rules: StaticRoutingRuleSet | None = None,
    max_escalations: int | None = None,
    cost_model: AdaptiveCostModel | None = None,
) -> StepRouter:
    """Instantiate a routing strategy (A, B, C, D, E, or F) with strict validation."""
    if strategy_id != RoutingStrategyId.C and static_rules is not None:
        raise ValueError(f"Strategy {strategy_id.value} cannot accept static_rules")
    if (
        strategy_id not in (RoutingStrategyId.D, RoutingStrategyId.E)
        and max_escalations is not None
    ):
        raise ValueError(f"Strategy {strategy_id.value} cannot accept max_escalations")
    if strategy_id not in (RoutingStrategyId.E, RoutingStrategyId.F) and cost_model is not None:
        raise ValueError(f"Strategy {strategy_id.value} cannot accept cost_model")
    if strategy_id == RoutingStrategyId.A:
        return FixedSmallRouter()
    if strategy_id == RoutingStrategyId.B:
        return FixedLargeRouter()
    if strategy_id == RoutingStrategyId.C:
        return StaticRuleRouter(rule_set=static_rules or DEFAULT_STATIC_STEP_RULES)
    if strategy_id == RoutingStrategyId.D:
        return CascadeRouter(
            max_escalations=MAX_WORKFLOW_STEPS if max_escalations is None else max_escalations
        )
    if strategy_id == RoutingStrategyId.E:
        return AdaptiveStepRouter(
            cost_model=cost_model,
            max_escalations=MAX_WORKFLOW_STEPS if max_escalations is None else max_escalations,
        )
    if strategy_id == RoutingStrategyId.F:
        return AdaptiveRequestRouter(cost_model=cost_model)
    raise ValueError(f"Unsupported routing strategy: {strategy_id!r}")


__all__ = [
    "AdaptiveRequestEvaluation",
    "AdaptiveRequestRouter",
    "AdaptiveRoutingEvaluation",
    "AdaptiveStepRouter",
    "CascadeRouter",
    "DEFAULT_STATIC_STEP_RULES",
    "FixedLargeRouter",
    "FixedSmallRouter",
    "RequestCostSelection",
    "StaticRuleRouter",
    "build_router",
    "observe_approved_residency",
]
