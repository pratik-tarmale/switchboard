"""Pure shared cost primitives for E/F; no strategy or runtime execution.

All latency numbers returned here are predictions, never benchmark measurements.
"""

from __future__ import annotations

from enum import StrEnum
from math import sqrt

from pydantic import Field, StrictBool, StrictFloat, StrictInt, model_validator

from switchboard.config import VERIFIED_LARGE_MODEL, VERIFIED_SMALL_MODEL
from switchboard.contracts import ModelTier, ResidencyRegime, StrictContractModel
from switchboard.planner.contracts import StepKind
from switchboard.router.features import RoutingBudget, RoutingFeatures, StepComplexity


class TimingCalibration(StrictContractModel):
    tier: ModelTier
    model_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    prefill_tokens_per_s: StrictFloat = Field(ge=0.01, le=1_000_000)
    decode_tokens_per_s: StrictFloat = Field(ge=0.01, le=1_000_000)
    cold_load_ms: StrictFloat = Field(ge=0, le=120_000)
    switch_load_ms: StrictFloat = Field(ge=0, le=120_000)
    warm_load_ms: StrictFloat = Field(ge=0, le=120_000)
    unload_ms: StrictFloat = Field(ge=0, le=120_000)
    source: str = Field(min_length=1, max_length=256)


class QualityCalibration(StrictContractModel):
    """Independent dev-task counts, not repeated calls or self-reported confidence.

    Conditional LARGE calibration must count LARGE attempts following eligible
    SMALL failures, rather than unconditionally successful LARGE tasks.
    """

    step_kind: StepKind
    complexity: StepComplexity
    tier: ModelTier
    after_small_failure: StrictBool = False
    task_count: StrictInt = Field(ge=1, le=100_000)
    successes: StrictInt = Field(ge=0, le=100_000)
    eligible_failures: StrictInt = Field(ge=0, le=100_000)
    max_prompt_tokens: StrictInt = Field(ge=1, le=2048)
    max_output_tokens: StrictInt = Field(ge=1, le=256)
    max_evidence_count: StrictInt = Field(ge=0, le=32)
    max_schema_fields: StrictInt = Field(ge=1, le=64)
    development_source: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _validate_counts(self) -> QualityCalibration:
        if self.successes + self.eligible_failures > self.task_count:
            raise ValueError("successes and eligible failures must be disjoint task outcomes")
        if self.after_small_failure and self.tier != ModelTier.LARGE:
            raise ValueError("conditional escalation calibration must target LARGE")
        if self.step_kind not in {
            StepKind.LLM_EXTRACT,
            StepKind.LLM_DRAFT,
            StepKind.LLM_QA,
            StepKind.LLM_SUMMARY,
        }:
            raise ValueError("quality calibration must describe an LLM step")
        return self


class ProbabilityEstimate(StrictContractModel):
    mean: StrictFloat | None = Field(default=None, ge=0, le=1)
    lower: StrictFloat = Field(ge=0, le=1)
    upper: StrictFloat = Field(ge=0, le=1)
    task_count: StrictInt = Field(ge=0)
    source: str

    @model_validator(mode="after")
    def _validate_interval(self) -> ProbabilityEstimate:
        if self.lower > self.upper or (
            self.mean is not None and not self.lower <= self.mean <= self.upper
        ):
            raise ValueError("invalid probability interval")
        return self


def _probability(k: int, n: int, source: str) -> ProbabilityEstimate:
    if not n:
        return ProbabilityEstimate(lower=0.0, upper=1.0, task_count=0, source=source)
    # Wilson 95% marginal interval; approximate uncertainty, not a quality guarantee.
    p = k / n
    z = 1.959963984540054
    d = 1 + z * z / n
    center = (p + z * z / (2 * n)) / d
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return ProbabilityEstimate(
        mean=p,
        lower=max(0.0, min(p, center - half)),
        upper=min(1.0, max(p, center + half)),
        task_count=n,
        source=source,
    )


def _extract_counts(est: ProbabilityEstimate) -> tuple[int, int]:
    if est.task_count <= 0 or est.mean is None:
        return 0, 0
    return max(0, min(est.task_count, round(est.mean * est.task_count))), est.task_count


def _beta_score(successes: int, total: int, penalty_z: float) -> float:
    """Uniform Beta(1, 1) posterior mean minus z standard errors; 0.0 when uncalibrated."""
    if total <= 0:
        return 0.0
    mean = (successes + 1) / (total + 2)
    sd = sqrt(mean * (1.0 - mean) / (total + 3))
    return max(0.0, mean - penalty_z * sd)


class RecoveryPolicyMode(StrEnum):
    """Adaptive routing eligibility and statistical-uncertainty recovery policies."""

    STRICT_WILSON_ABSTAIN = "strict_wilson_abstain"
    BETA_PENALIZED_ABSTAIN = "beta_penalized_abstain"
    STRICT_OR_LARGE_FALLBACK = "strict_or_large_fallback"
    BETA_OR_LARGE_FALLBACK = "beta_or_large_fallback"


class CostPolicy(StrictContractModel):
    quality_threshold: StrictFloat = Field(default=0.8, gt=0, le=1)
    # Stage 0 did not measure ResourceGuard. Explicit assumption, NOT a measurement
    # or a hard upper bound. Larger than Stage 1D single-check observations.
    resource_check_ms: StrictFloat | None = Field(default=100.0, ge=0, le=10_000)
    recovery_mode: RecoveryPolicyMode = RecoveryPolicyMode.STRICT_WILSON_ABSTAIN
    beta_penalty_z: StrictFloat = Field(default=1.0, ge=0.0, le=3.0)
    require_calibration_for_fallback: StrictBool = True
    # Explicit experimental policy: retain original observed-support behavior by default.
    allow_within_ctx_prompt_fallback: StrictBool = False


class LatencyBreakdown(StrictContractModel):
    prefill_ms: StrictFloat = Field(ge=0)
    decoding_ms: StrictFloat = Field(ge=0)
    loading_ms: StrictFloat = Field(ge=0)
    switching_ms: StrictFloat = Field(ge=0)
    resource_check_ms: StrictFloat = Field(ge=0)

    @property
    def total_ms(self) -> float:
        return (
            self.prefill_ms
            + self.decoding_ms
            + self.loading_ms
            + self.switching_ms
            + self.resource_check_ms
        )


class TierCostEstimate(StrictContractModel):
    tier: ModelTier
    initial: LatencyBreakdown | None
    escalation: LatencyBreakdown | None
    success: ProbabilityEstimate
    eligible_failure: ProbabilityEstimate
    expected_latency_ms: StrictFloat | None = Field(default=None, ge=0)
    expected_escalation_ms: StrictFloat | None = Field(default=None, ge=0)
    budget_latency_ms: StrictFloat | None = Field(default=None, ge=0)
    quality_score: StrictFloat | None = Field(default=None, ge=0, le=1)
    escalation_enabled: StrictBool
    quality_eligible: StrictBool
    budget_eligible: StrictBool
    assumptions: tuple[str, ...]


class CostSelection(StrictContractModel):
    selected_tier: ModelTier | None
    estimates: tuple[TierCostEstimate, ...]
    reason: str
    used_fallback: StrictBool = False


class RequestCostEstimate(StrictContractModel):
    """Fixed-tier request cost primitive."""

    tier: ModelTier
    steps: tuple[TierCostEstimate, ...]
    expected_latency_ms: StrictFloat | None = Field(default=None, ge=0)
    budget_latency_ms: StrictFloat | None = Field(default=None, ge=0)
    success_lower: StrictFloat = Field(ge=0, le=1)
    success_upper: StrictFloat = Field(ge=0, le=1)
    quality_score: StrictFloat | None = Field(default=None, ge=0, le=1)
    quality_eligible: StrictBool
    budget_eligible: StrictBool
    assumptions: tuple[str, ...]


class RequestCostSelection(StrictContractModel):
    """Aggregate request-level model selection and per-tier cumulative plan estimates."""

    selected_tier: ModelTier | None
    estimates: tuple[RequestCostEstimate, ...]
    reason: str
    used_fallback: StrictBool = False


def stage0_p1_timings() -> tuple[TimingCalibration, ...]:
    """Stage 0 medians, GPU only, pinned Q4_K_M pair at num_ctx=2048.

    Source summary SHA-256 ef5490a284beb1b38d5bd2c28786a036bd53cf7596389f73539b8ca23033afe0.
    Switching load replaces cold load; unload is separate, excluding settle sleep.
    """
    source = "bench/results/stage0_summary.json (R1/R2/R3); STAGE_0_REPORT.md unload max"
    return (
        TimingCalibration(
            tier=ModelTier.SMALL,
            model_digest=VERIFIED_SMALL_MODEL.digest,
            prefill_tokens_per_s=10767.0,
            decode_tokens_per_s=186.65,
            cold_load_ms=1956.02,
            switch_load_ms=2719.88,
            warm_load_ms=17.13,
            unload_ms=42.9,
            source=source,
        ),
        TimingCalibration(
            tier=ModelTier.LARGE,
            model_digest=VERIFIED_LARGE_MODEL.digest,
            prefill_tokens_per_s=2708.29,
            decode_tokens_per_s=52.94,
            cold_load_ms=4498.45,
            switch_load_ms=4707.97,
            warm_load_ms=19.56,
            unload_ms=42.9,
            source=source,
        ),
    )


class AdaptiveCostModel:
    """Deterministic predictions shared by future E/F adapters.

    A missing cell is unknown. It is never replaced by four-task smoke accuracy.
    Timing calibrations are explicit so another hardware profile cannot silently
    inherit P1 rates. ResourceGuard remains mandatory at actual execution time.
    """

    def __init__(
        self,
        *,
        timings: tuple[TimingCalibration, ...],
        quality: tuple[QualityCalibration, ...] = (),
        policy: CostPolicy | None = None,
    ) -> None:
        if len({t.tier for t in timings}) != len(timings):
            raise ValueError("duplicate timing tier")
        for timing in timings:
            expected = (
                VERIFIED_SMALL_MODEL if timing.tier == ModelTier.SMALL else VERIFIED_LARGE_MODEL
            )
            if timing.model_digest != expected.digest:
                raise ValueError("timing calibration model digest mismatch")
        keys = [(q.step_kind, q.complexity, q.tier, q.after_small_failure) for q in quality]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate quality calibration cell")
        self._timings = timings
        self._quality = quality
        self._policy = policy or CostPolicy()

    def _quality_estimates(
        self, f: RoutingFeatures, tier: ModelTier, conditional: bool = False
    ) -> tuple[ProbabilityEstimate, ProbabilityEstimate]:
        for q in self._quality:
            if (
                q.step_kind == f.step_kind
                and q.complexity == f.complexity
                and q.tier == tier
                and q.after_small_failure == conditional
                and f.prompt_tokens <= q.max_prompt_tokens
                and f.output_token_cap <= q.max_output_tokens
                and f.evidence_count <= q.max_evidence_count
                and f.schema_field_count <= q.max_schema_fields
            ):
                return (
                    _probability(q.successes, q.task_count, q.development_source),
                    _probability(q.eligible_failures, q.task_count, q.development_source),
                )
        unknown = _probability(0, 0, "missing_or_out_of_scope_development_calibration")
        return unknown, unknown

    def _latency(self, f: RoutingFeatures, tier: ModelTier) -> LatencyBreakdown | None:
        t = next((t for t in self._timings if t.tier == tier), None)
        check = self._policy.resource_check_ms
        if t is None or check is None:
            return None
        residents = f.resident_tiers
        warm = residents is not None and tier in residents
        switching = (
            not warm
            and f.regime == ResidencyRegime.SINGLE_MODEL
            and (residents is None or bool(residents))
        )
        load = t.warm_load_ms if warm else t.switch_load_ms if switching else t.cold_load_ms
        return LatencyBreakdown(
            prefill_ms=f.prompt_tokens / t.prefill_tokens_per_s * 1000,
            decoding_ms=f.output_token_cap / t.decode_tokens_per_s * 1000,
            loading_ms=load,
            switching_ms=t.unload_ms if switching else 0.0,
            resource_check_ms=check * (2 if switching else 1),
        )

    def estimate(self, features: RoutingFeatures, tier: ModelTier) -> TierCostEstimate:
        f = features
        initial = self._latency(f, tier)
        raw_success, raw_failure = self._quality_estimates(f, tier)
        success, failure = raw_success, raw_failure
        b = f.budget
        available_attempts = b.remaining_attempts - b.reserved_attempts
        escalate = (
            tier == ModelTier.SMALL
            and f.escalation_allowed
            and b.remaining_escalations >= 1
            and available_attempts >= 2
        )
        assumptions = [
            "Predictions, not measurements; Stage 0 median rates assume P1 GPU offload.",
            "Decode uses output cap; no KV-cache speedup assumed.",
            "No transport/validation/tool time calibrated; these components remain unmodelled.",
            "Resource-check cost is an explicit policy assumption; runtime guard still required.",
            "Wilson 95% marginal intervals are approximate; composed bounds are not joint CIs.",
            "Budget latency is a scenario estimate, not a deadline guarantee.",
        ]
        assumptions.extend(t.source for t in self._timings)
        if f.prompt_size_assumed:
            assumptions.append("Missing prompt size replaced by full available context.")
        if f.resident_tiers is None:
            assumptions.append("Unknown residency charged as cold/switch, never warm.")
        if success.mean is None:
            assumptions.append("Missing quality cell: unknown [0,1]; no assumed LARGE success.")
        escalation = None
        raw_conditional: ProbabilityEstimate | None = None
        expected = initial.total_ms if initial is not None else None
        expected_escalation = 0.0 if initial is not None else None
        budget_latency = expected
        if escalate:
            # Initial SMALL attempt leaves SMALL resident. P1-B retains observed LARGE.
            residents = (
                (ModelTier.SMALL,)
                if f.regime == ResidencyRegime.SINGLE_MODEL
                else tuple(dict.fromkeys((*(f.resident_tiers or ()), ModelTier.SMALL)))
            )
            after = RoutingFeatures.model_validate(
                {
                    **f.model_dump(),
                    "resident_tiers": residents,
                }
            )
            escalation = self._latency(after, ModelTier.LARGE)
            conditional, _ = self._quality_estimates(f, ModelTier.LARGE, conditional=True)
            raw_conditional = conditional
            assumptions.append(
                "Only eligible validator failures enter one SMALL-to-LARGE fallback."
            )
            if conditional.mean is None:
                assumptions.append("Conditional LARGE success unknown; no fallback quality credit.")
            success = ProbabilityEstimate(
                mean=(
                    success.mean + failure.mean * conditional.mean
                    if success.mean is not None
                    and failure.mean is not None
                    and conditional.mean is not None
                    else None
                ),
                lower=min(1.0, success.lower + failure.lower * conditional.lower),
                upper=min(1.0, success.upper + failure.upper * conditional.upper),
                task_count=min(success.task_count, conditional.task_count),
                source="initial success + eligible failure * conditional fallback success",
            )
            if initial is not None and escalation is not None:
                # Unknown eligible failure rate: charge fallback with probability 1.
                expected_escalation = (
                    failure.mean if failure.mean is not None else 1.0
                ) * escalation.total_ms
                expected = initial.total_ms + expected_escalation
                # Budget protects the full eligible fallback path, not only its mean.
                budget_latency = initial.total_ms + escalation.total_ms
            else:
                expected = budget_latency = expected_escalation = None
        mode = self._policy.recovery_mode
        if mode in (
            RecoveryPolicyMode.STRICT_WILSON_ABSTAIN,
            RecoveryPolicyMode.STRICT_OR_LARGE_FALLBACK,
        ):
            quality_score = success.lower
        else:
            z = float(self._policy.beta_penalty_z)
            s_k, s_n = _extract_counts(raw_success)
            init_score = _beta_score(s_k, s_n, z)
            if not escalate:
                quality_score = init_score
            else:
                f_k, f_n = _extract_counts(raw_failure)
                c_k, c_n = (
                    _extract_counts(raw_conditional) if raw_conditional is not None else (0, 0)
                )
                cond_score = _beta_score(c_k, c_n, z) if s_n > 0 and c_n > 0 else 0.0
                fail_score = _beta_score(f_k, f_n, z)
                quality_score = min(1.0, init_score + fail_score * cond_score)
            assumptions.append(f"Recovery scoring mode={mode.value} (Beta(1,1) penalty_z={z:.2f}).")
        quality_ok = quality_score >= self._policy.quality_threshold
        budget_ok = (
            available_attempts >= 1
            and budget_latency is not None
            and budget_latency <= b.remaining_latency_ms - b.reserved_latency_ms
        )
        return TierCostEstimate(
            tier=tier,
            initial=initial,
            escalation=escalation,
            success=success,
            eligible_failure=failure,
            expected_latency_ms=expected,
            expected_escalation_ms=expected_escalation,
            budget_latency_ms=budget_latency,
            quality_score=quality_score,
            escalation_enabled=escalate,
            quality_eligible=quality_ok,
            budget_eligible=budget_ok,
            assumptions=tuple(assumptions),
        )

    @property
    def policy(self) -> CostPolicy:
        return self._policy

    def _allows_large_fallback(self) -> bool:
        return self._policy.recovery_mode in (
            RecoveryPolicyMode.STRICT_OR_LARGE_FALLBACK,
            RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
        )

    def _has_structural_large_calibration(self, f: RoutingFeatures) -> bool:
        """True if LARGE dev calibration covers this step/evidence/schema/cap within num_ctx."""
        return any(
            q.step_kind == f.step_kind
            and q.complexity == f.complexity
            and q.tier == ModelTier.LARGE
            and not q.after_small_failure
            and f.output_token_cap <= q.max_output_tokens
            and f.evidence_count <= q.max_evidence_count
            and f.schema_field_count <= q.max_schema_fields
            for q in self._quality
        )

    def step_fallback_calibrated(
        self, f: RoutingFeatures, estimates: tuple[TierCostEstimate, ...]
    ) -> bool:
        """Check whether conservative LARGE step fallback has calibrated structural support."""
        if not self._policy.require_calibration_for_fallback:
            return True
        if any(e.success.task_count >= 1 for e in estimates):
            return True
        return (
            self._policy.allow_within_ctx_prompt_fallback
            and self._has_structural_large_calibration(f)
        )

    def request_fallback_calibrated(
        self,
        features: tuple[RoutingFeatures, ...],
        estimates: tuple[RequestCostEstimate, ...],
    ) -> bool:
        """Check whether conservative LARGE request fallback has support on every LLM step."""
        if not self._policy.require_calibration_for_fallback:
            return True
        large = next((e for e in estimates if e.tier == ModelTier.LARGE), None)
        if large is None:
            return False
        for idx, feat in enumerate(features):
            has_exact = any(est.steps[idx].success.task_count >= 1 for est in estimates)
            has_structural = (
                self._policy.allow_within_ctx_prompt_fallback
                and self._has_structural_large_calibration(feat)
            )
            if not (has_exact or has_structural):
                return False
        return True

    def select(self, features: RoutingFeatures) -> CostSelection:
        """Select cheapest eligible tier (SMALL on ties), or apply explicit recovery policy."""
        estimates = tuple(self.estimate(features, tier) for tier in ModelTier)
        eligible = [
            e
            for e in estimates
            if e.quality_eligible and e.budget_eligible and e.expected_latency_ms is not None
        ]
        chosen = min(
            eligible,
            key=lambda e: (
                e.expected_latency_ms if e.expected_latency_ms is not None else float("inf"),
                0 if e.tier == ModelTier.SMALL else 1,
            ),
            default=None,
        )
        if chosen is not None:
            return CostSelection(
                selected_tier=chosen.tier,
                estimates=estimates,
                used_fallback=False,
                reason="Minimum expected latency among quality/budget eligible tiers.",
            )
        if self._allows_large_fallback():
            large = next((e for e in estimates if e.tier == ModelTier.LARGE), None)
            has_cal = self.step_fallback_calibrated(features, estimates)
            if (
                large is not None
                and has_cal
                and large.budget_eligible
                and large.expected_latency_ms is not None
            ):
                exact_cal = large.success.task_count >= 1
                scope_note = (
                    f"statistical uncertainty below {self._policy.quality_threshold:.2f}"
                    if exact_cal
                    else (
                        "prompt length exceeded calibrated sample max within validated "
                        "num_ctx=2048 envelope (no probability extrapolated)"
                    )
                )
                return CostSelection(
                    selected_tier=ModelTier.LARGE,
                    estimates=estimates,
                    used_fallback=True,
                    reason=(
                        f"Conservative LARGE fallback under {self._policy.recovery_mode.value}: "
                        f"{scope_note}; execution-time validators and ResourceGuard remain active."
                    ),
                )
        return CostSelection(
            selected_tier=None,
            estimates=estimates,
            used_fallback=False,
            reason="No tier has sufficient quality evidence and budget.",
        )

    def estimate_request(
        self, features: tuple[RoutingFeatures, ...], tier: ModelTier
    ) -> RequestCostEstimate:
        """Estimate a fixed-tier generation plan using the same step estimator.

        Features carry one shared initial observation and budget. Propagate
        residency and reserve full fallback paths. After an uncertain single-slot
        fallback, unknown residency prevents optimistic warm reuse. Execution may
        terminate early on failures; this is a conditional full-plan prediction.
        """
        if not 1 <= len(features) <= 6:
            raise ValueError("request estimation requires 1..6 generation steps")
        first = features[0]
        if any(
            (f.budget, f.regime, f.resident_tiers)
            != (first.budget, first.regime, first.resident_tiers)
            for f in features
        ):
            raise ValueError("request features require a shared initial budget and residency")
        budget = first.budget
        residents = first.resident_tiers
        estimates = []
        for f in features:
            current = RoutingFeatures.model_validate(
                {
                    **f.model_dump(),
                    "budget": budget,
                    "resident_tiers": residents,
                }
            )
            e = self.estimate(current, tier)
            estimates.append(e)
            budget = RoutingBudget(
                remaining_attempts=max(
                    0, budget.remaining_attempts - (2 if e.escalation_enabled else 1)
                ),
                remaining_escalations=max(
                    0, budget.remaining_escalations - (1 if e.escalation_enabled else 0)
                ),
                remaining_latency_ms=max(
                    0.0,
                    budget.remaining_latency_ms
                    - (
                        e.budget_latency_ms
                        if e.budget_latency_ms is not None
                        else budget.remaining_latency_ms
                    ),
                ),
                reserved_attempts=budget.reserved_attempts,
                reserved_latency_ms=budget.reserved_latency_ms,
            )
            if f.regime == ResidencyRegime.SINGLE_MODEL:
                residents = None if e.escalation_enabled else (tier,)
            else:
                residents = tuple(dict.fromkeys((*(residents or ()), tier)))
        expected = (
            sum(e.expected_latency_ms for e in estimates if e.expected_latency_ms is not None)
            if all(e.expected_latency_ms is not None for e in estimates)
            else None
        )
        full_path = (
            sum(e.budget_latency_ms for e in estimates if e.budget_latency_ms is not None)
            if all(e.budget_latency_ms is not None for e in estimates)
            else None
        )
        # Union bound does not assume independent step successes.
        lower = max(0.0, 1 - sum(1 - e.success.lower for e in estimates))
        upper = min(e.success.upper for e in estimates)
        step_scores = [
            e.quality_score if e.quality_score is not None else e.success.lower for e in estimates
        ]
        req_score = max(0.0, 1.0 - sum(1.0 - s for s in step_scores))
        return RequestCostEstimate(
            tier=tier,
            steps=tuple(estimates),
            expected_latency_ms=expected,
            budget_latency_ms=full_path,
            success_lower=lower,
            success_upper=upper,
            quality_score=req_score,
            quality_eligible=req_score >= self._policy.quality_threshold,
            budget_eligible=all(e.budget_eligible for e in estimates),
            assumptions=(
                "Conditional full-plan prediction, not expected early-termination runtime.",
                "Union-bound quality; no independence assumption or joint-CI guarantee.",
                "Full fallback paths reserve budgets; uncertain residency uses cold/switch cost.",
            ),
        )

    def select_request(self, features: tuple[RoutingFeatures, ...]) -> RequestCostSelection:
        """Select a fixed-tier workflow plan using the identical recovery policy as select()."""
        estimates = tuple(self.estimate_request(features, tier) for tier in ModelTier)
        eligible = [
            e
            for e in estimates
            if e.quality_eligible and e.budget_eligible and e.expected_latency_ms is not None
        ]
        chosen = min(
            eligible,
            key=lambda e: (
                e.expected_latency_ms if e.expected_latency_ms is not None else float("inf"),
                0 if e.tier == ModelTier.SMALL else 1,
            ),
            default=None,
        )
        if chosen is not None:
            return RequestCostSelection(
                selected_tier=chosen.tier,
                estimates=estimates,
                used_fallback=False,
                reason=(
                    "Minimum aggregate workflow latency among quality/budget eligible "
                    "fixed-tier plans."
                ),
            )
        if self._allows_large_fallback():
            large = next((e for e in estimates if e.tier == ModelTier.LARGE), None)
            has_cal = self.request_fallback_calibrated(features, estimates)
            if (
                large is not None
                and has_cal
                and large.budget_eligible
                and large.expected_latency_ms is not None
            ):
                exact_cal = all(s.success.task_count >= 1 for s in large.steps)
                scope_note = (
                    f"union-bound sample uncertainty below {self._policy.quality_threshold:.2f}"
                    if exact_cal
                    else (
                        "prompt length exceeded calibrated sample max within validated "
                        "num_ctx=2048 envelope (no probability extrapolated)"
                    )
                )
                return RequestCostSelection(
                    selected_tier=ModelTier.LARGE,
                    estimates=estimates,
                    used_fallback=True,
                    reason=(
                        f"Conservative LARGE request fallback under "
                        f"{self._policy.recovery_mode.value}: {scope_note}; "
                        "execution-time validators and ResourceGuard remain active."
                    ),
                )
        return RequestCostSelection(
            selected_tier=None,
            estimates=estimates,
            used_fallback=False,
            reason="No single-tier workflow plan has sufficient quality evidence and budget.",
        )
