"""Development-only calibration contracts, aggregation, and leakage guards for Strategies E/F."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator

from switchboard.config import HARDWARE_VALIDATED_MAX_CTX
from switchboard.contracts import ModelTier, StrictContractModel, TaskTerminalOutcome
from switchboard.planner.contracts import StepKind, WorkflowKind
from switchboard.router.contracts import ESCALATION_ELIGIBLE_CATEGORIES, REQUIRED_LLM_STEP_KINDS
from switchboard.router.cost_model import (
    ProbabilityEstimate,
    QualityCalibration,
    TimingCalibration,
    _probability,
    stage0_p1_timings,
)
from switchboard.router.features import StepComplexity

DatasetSplit = Literal["dev", "held_out"]


class DevCalibrationEpisode(StrictContractModel):
    """One independent development-task step outcome used for empirical E/F calibration."""

    task_id: str = Field(min_length=1, max_length=64)
    doc_family: str = Field(min_length=1, max_length=64)
    split: DatasetSplit = "dev"
    workflow_kind: WorkflowKind
    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    complexity: StepComplexity
    tier: ModelTier
    after_small_failure: StrictBool = False
    prompt_tokens: StrictInt = Field(ge=1, le=HARDWARE_VALIDATED_MAX_CTX)
    output_token_cap: StrictInt = Field(ge=1, le=256)
    evidence_count: StrictInt = Field(ge=0, le=32)
    schema_field_count: StrictInt = Field(ge=1, le=64)
    succeeded: StrictBool
    eligible_failure: StrictBool = False
    failure_category: str | None = Field(default=None, min_length=1, max_length=64)
    terminal_outcome: TaskTerminalOutcome
    measured_latency_ms: StrictFloat = Field(ge=0.0, le=3_600_000.0)

    @field_validator("split")
    @classmethod
    def _reject_non_dev_split(cls, value: DatasetSplit) -> DatasetSplit:
        if value != "dev":
            raise ValueError(
                f"Calibration strictly forbids '{value}' split; only 'dev' tasks are permitted"
            )
        return value

    @field_validator("doc_family", "task_id")
    @classmethod
    def _reject_heldout_marker(cls, value: str) -> str:
        lower = value.lower()
        if "held_out" in lower or "heldout" in lower or "bench_test" in lower:
            raise ValueError(f"Calibration identifier leaks held-out marker: {value!r}")
        return value

    @field_validator("step_kind")
    @classmethod
    def _validate_llm_step(cls, value: StepKind) -> StepKind:
        if value not in REQUIRED_LLM_STEP_KINDS:
            raise ValueError(f"Calibration episode requires an LLM StepKind, got {value.value}")
        return value

    @model_validator(mode="after")
    def _validate_consistency(self) -> DevCalibrationEpisode:
        if self.succeeded and self.eligible_failure:
            raise ValueError("Episode cannot be both succeeded=True and eligible_failure=True")
        if self.after_small_failure and self.tier != ModelTier.LARGE:
            raise ValueError("Conditional after_small_failure episodes must target ModelTier.LARGE")
        if self.eligible_failure and self.failure_category not in ESCALATION_ELIGIBLE_CATEGORIES:
            raise ValueError(
                f"eligible_failure=True requires failure_category in "
                f"{sorted(ESCALATION_ELIGIBLE_CATEGORIES)}, got {self.failure_category!r}"
            )
        return self


class CalibrationUncertaintySummary(StrictContractModel):
    """Explicit Wilson 95% uncertainty interval paired with raw independent sample counts."""

    step_kind: StepKind
    complexity: StepComplexity
    tier: ModelTier
    after_small_failure: StrictBool
    task_count: StrictInt = Field(ge=1)
    successes: StrictInt = Field(ge=0)
    eligible_failures: StrictInt = Field(ge=0)
    other_failures: StrictInt = Field(ge=0)
    success_estimate: ProbabilityEstimate
    eligible_failure_estimate: ProbabilityEstimate
    meets_quality_threshold: StrictBool
    quality_threshold: StrictFloat = Field(gt=0.0, le=1.0)


class DevCalibrationArtifact(StrictContractModel):
    """Shared versioned E/F development calibration artifact with strict provenance."""

    schema_version: Literal["switchboard.dev_calibration.v1"] = "switchboard.dev_calibration.v1"
    created_utc: str = Field(min_length=10, max_length=64)
    corpus_id: str = Field(min_length=1, max_length=64)
    corpus_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    split: Literal["dev"] = "dev"
    split_methodology: str = Field(min_length=1, max_length=512)
    source_episodes_path: str = Field(min_length=1, max_length=256)
    episode_count: StrictInt = Field(ge=1)
    distinct_task_count: StrictInt = Field(ge=1)
    distinct_doc_families: tuple[str, ...] = Field(min_length=1)
    quality_threshold_policy: StrictFloat = Field(default=0.8, gt=0.0, le=1.0)
    resource_guard_assumed_ms: StrictFloat = Field(default=100.0, ge=0.0, le=10_000.0)
    distinction_note: str = Field(min_length=1, max_length=512)
    timing_calibrations: tuple[TimingCalibration, ...] = Field(min_length=1)
    quality_calibrations: tuple[QualityCalibration, ...] = Field(min_length=1)
    uncertainty_summaries: tuple[CalibrationUncertaintySummary, ...] = Field(min_length=1)


def build_dev_calibration_artifact(
    episodes: tuple[DevCalibrationEpisode, ...] | list[DevCalibrationEpisode],
    *,
    corpus_id: str,
    corpus_hash: str,
    created_utc: str,
    source_episodes_path: str,
    split_methodology: str = (
        "Spec Section 7 / D6: disjoint dev document families only (40/60 split discipline; "
        "zero held-out tasks or bench-v1 families)."
    ),
    quality_threshold: float = 0.8,
) -> DevCalibrationArtifact:
    """Aggregate unique independent dev episodes into a shared E/F calibration artifact."""
    if not episodes:
        raise ValueError("Cannot build calibration artifact from zero development episodes")

    seen_keys: set[tuple[str, str, ModelTier, bool]] = set()
    grouped: dict[
        tuple[StepKind, StepComplexity, ModelTier, bool], list[DevCalibrationEpisode]
    ] = {}
    doc_families: set[str] = set()
    task_ids: set[str] = set()

    for ep in episodes:
        if ep.split != "dev":
            raise ValueError(f"Rejected non-dev episode {ep.task_id}")
        dedup_key = (ep.task_id, ep.step_id, ep.tier, ep.after_small_failure)
        if dedup_key in seen_keys:
            raise ValueError(
                f"Duplicate task/step episode rejected to avoid repeated-sample leakage: "
                f"{dedup_key}"
            )
        seen_keys.add(dedup_key)
        doc_families.add(ep.doc_family)
        task_ids.add(ep.task_id)
        cell_key = (ep.step_kind, ep.complexity, ep.tier, ep.after_small_failure)
        grouped.setdefault(cell_key, []).append(ep)

    calibrations: list[QualityCalibration] = []
    summaries: list[CalibrationUncertaintySummary] = []

    for cell_key in sorted(grouped, key=lambda k: (k[0].value, k[1].value, k[2].value, k[3])):
        cell_eps = grouped[cell_key]
        step_kind, complexity, tier, after_small = cell_key
        n = len(cell_eps)
        successes = sum(1 for e in cell_eps if e.succeeded)
        eligible_failures = sum(1 for e in cell_eps if e.eligible_failure)
        other_failures = n - successes - eligible_failures
        source_label = (
            f"{source_episodes_path} [corpus={corpus_id}, n={n}, k={successes}, "
            f"split=dev, cond={after_small}]"
        )[:256]

        calibrations.append(
            QualityCalibration(
                step_kind=step_kind,
                complexity=complexity,
                tier=tier,
                after_small_failure=after_small,
                task_count=n,
                successes=successes,
                eligible_failures=eligible_failures,
                max_prompt_tokens=max(e.prompt_tokens for e in cell_eps),
                max_output_tokens=max(e.output_token_cap for e in cell_eps),
                max_evidence_count=max(e.evidence_count for e in cell_eps),
                max_schema_fields=max(e.schema_field_count for e in cell_eps),
                development_source=source_label,
            )
        )
        s_est = _probability(successes, n, source_label)
        f_est = _probability(eligible_failures, n, source_label)
        summaries.append(
            CalibrationUncertaintySummary(
                step_kind=step_kind,
                complexity=complexity,
                tier=tier,
                after_small_failure=after_small,
                task_count=n,
                successes=successes,
                eligible_failures=eligible_failures,
                other_failures=other_failures,
                success_estimate=s_est,
                eligible_failure_estimate=f_est,
                meets_quality_threshold=s_est.lower >= quality_threshold,
                quality_threshold=quality_threshold,
            )
        )

    distinction_note = (
        "Measured inputs: Stage 0 P1 median prefill/decode/load/unload rates and independent "
        "dev-task success counts (Wilson 95% intervals). Policy assumptions: 100.0ms per "
        "ResourceGuard check (200.0ms on single-slot switch), decode output-cap assumption, "
        "and provisional 0.8 quality lower-bound threshold (never relaxed)."
    )

    return DevCalibrationArtifact(
        created_utc=created_utc,
        corpus_id=corpus_id,
        corpus_hash=corpus_hash,
        split="dev",
        split_methodology=split_methodology,
        source_episodes_path=source_episodes_path,
        episode_count=len(episodes),
        distinct_task_count=len(task_ids),
        distinct_doc_families=tuple(sorted(doc_families)),
        quality_threshold_policy=quality_threshold,
        resource_guard_assumed_ms=100.0,
        distinction_note=distinction_note,
        timing_calibrations=stage0_p1_timings(),
        quality_calibrations=tuple(calibrations),
        uncertainty_summaries=tuple(summaries),
    )


def load_quality_calibrations(path: str | Path) -> tuple[QualityCalibration, ...]:
    """Load validated dev-only QualityCalibration records from array or DevCalibrationArtifact."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return tuple(QualityCalibration.model_validate(item) for item in raw)
    if isinstance(raw, dict):
        artifact = DevCalibrationArtifact.model_validate(raw)
        return artifact.quality_calibrations
    raise ValueError(
        "Calibration JSON must be a QualityCalibration array or DevCalibrationArtifact object"
    )


__all__ = [
    "CalibrationUncertaintySummary",
    "DatasetSplit",
    "DevCalibrationArtifact",
    "DevCalibrationEpisode",
    "build_dev_calibration_artifact",
    "load_quality_calibrations",
]
