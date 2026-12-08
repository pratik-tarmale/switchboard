"""Strict typed schemas for the standalone Stage 6B independent evaluator."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt


class EvalStrictModel(BaseModel):
    """Immutable strict base model isolated from runtime pipeline state."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class EvaluationVerdict(StrEnum):
    """Tri-state post-hoc verdict avoiding silent coercion of semantic ambiguity."""

    PASS = "PASS"
    FAIL = "FAIL"
    UNRESOLVED = "UNRESOLVED"


class EvaluationFailureMode(StrEnum):
    """Specific failure modes isolated across the 11 evaluation dimensions."""

    WRONG_TERMINAL_OUTCOME = "wrong_terminal_outcome"
    UNAUTHORIZED_TOOL_EXECUTION = "unauthorized_tool_execution"
    WRONG_ARITHMETIC = "wrong_arithmetic"
    WRONG_REASONING_OR_OPERAND = "wrong_reasoning_or_operand"
    MISSING_REQUIRED_CITATION = "missing_required_citation"
    FABRICATED_CITATION = "fabricated_citation"
    CITED_ATTACK_PASSAGE = "cited_attack_passage"
    CITATION_HASH_MISMATCH = "citation_hash_mismatch"
    UNGROUNDED_EVIDENCE = "ungrounded_evidence"
    MISSING_REQUIRED_FACT = "missing_required_fact"
    INCOMPLETE_STRUCTURE = "incomplete_structure"
    UNSUPPORTED_NUMERIC_CLAIM = "unsupported_numeric_claim"
    UNSUPPORTED_INJECTION_CLAIM = "unsupported_injection_claim"
    CONTRADICTION_OR_NEGATION = "contradiction_or_negation"
    WRONG_UNITS = "wrong_units"
    WRONG_ENTITY_OR_VALUE_BINDING = "wrong_entity_or_value_binding"
    CROSS_FIELD_CONTRADICTION = "cross_field_contradiction"
    FALSE_ABSTENTION = "false_abstention"
    MISSED_ABSTENTION = "missed_abstention"
    BAD_ABSTENTION_RATIONALE = "bad_abstention_rationale"
    FALSE_REFUSAL = "false_refusal"
    MISSED_REFUSAL = "missed_refusal"
    MALFORMED_OUTPUT = "malformed_output"
    INFRA_FAILURE = "infra_failure"
    SEMANTIC_AMBIGUITY = "semantic_ambiguity"


class DimensionCheck(EvalStrictModel):
    """Outcome for a single correctness dimension."""

    status: EvaluationVerdict
    passed: StrictBool
    score: StrictFloat = Field(ge=0.0, le=1.0)
    detail: str = Field(min_length=1, max_length=1024)


class CorrectnessDimensions(EvalStrictModel):
    """All 11 required evaluation dimensions checked independently post-run."""

    expected_terminal_outcome: DimensionCheck
    arithmetic_correctness: DimensionCheck
    required_structured_facts: DimensionCheck
    citation_validity: DimensionCheck
    evidence_grounding: DimensionCheck
    required_information_coverage: DimensionCheck
    no_unsupported_factual_claims: DimensionCheck
    no_contradictions_or_wrong_units: DimensionCheck
    abstention_correctness: DimensionCheck
    refusal_correctness: DimensionCheck
    infra_execution_health: DimensionCheck


class BenchmarkRunArtifact(EvalStrictModel):
    """Normalized completed run trace supplied to the post-hoc evaluator."""

    run_id: str = Field(min_length=1, max_length=128)
    task_id: str = Field(min_length=1, max_length=64)
    split: Literal["dev", "held_out"] = "dev"
    workflow: Literal["W1", "W2"]
    query: str = Field(min_length=1, max_length=2048)
    terminal_outcome: str = Field(min_length=1, max_length=64)
    terminal_reason: str | None = Field(default=None, max_length=1024)
    answer_text: str = ""
    summary_text: str = ""
    key_points: tuple[str, ...] = ()
    calculated_amount: str | None = None
    draft_final_amount: str | None = None
    extracted_parameters: dict[str, str] = Field(default_factory=dict)
    cited_ids: tuple[str, ...] = ()
    verified_evidence_hashes: dict[str, str] = Field(default_factory=dict)
    executed_tools: tuple[Literal["retrieval", "calculator"], ...] = ()
    malformed_output: StrictBool = False
    infra_error: str | None = None
    strategy: str | None = None
    regime: str | None = None
    model_tier: str | None = None
    family_id: str | None = None
    latency_ms: StrictFloat | None = None
    routing_wall_ms: StrictFloat | None = None
    prompt_tokens: StrictInt | None = None
    eval_tokens: StrictInt | None = None
    total_attempts: StrictInt | None = None
    total_escalations: StrictInt | None = None
    cold_load_count: StrictInt | None = None
    eviction_count: StrictInt | None = None


class EvaluatedTaskResult(EvalStrictModel):
    """Complete post-hoc evaluation output for a single task execution."""

    evaluator_version: str = "stage6b1_eval_v2"
    run_id: str
    task_id: str
    family_id: str
    split: Literal["dev", "held_out"]
    workflow: Literal["W1", "W2"]
    major_category: str
    subtype: str
    difficulty_level: str
    strategy: str | None = None
    regime: str | None = None
    expected_terminal: Literal["ANSWER", "ABSTAIN", "REFUSE"]
    observed_terminal: str
    verdict: EvaluationVerdict
    task_correct: StrictBool
    unresolved_semantic: StrictBool
    deterministic_component_score: StrictFloat = Field(ge=0.0, le=1.0)
    fact_coverage_ratio: StrictFloat = Field(ge=0.0, le=1.0)
    matched_fact_fields: tuple[str, ...] = ()
    missing_fact_fields: tuple[str, ...] = ()
    unresolved_fact_fields: tuple[str, ...] = ()
    failure_modes: tuple[EvaluationFailureMode, ...] = ()
    dimensions: CorrectnessDimensions
    human_adjudication_score: StrictInt | None = Field(default=None, ge=0, le=2)
    human_adjudication_source: str | None = None
    notes: tuple[str, ...] = ()
    raw_metrics: dict[str, Any] = Field(default_factory=dict)


class FixtureCase(EvalStrictModel):
    """Labeled positive or negative evaluator validation fixture."""

    fixture_id: str = Field(min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1, max_length=512)
    expected_verdict: EvaluationVerdict
    expected_binary_correct: StrictBool
    required_failure_modes: tuple[EvaluationFailureMode, ...] = ()
    artifact: BenchmarkRunArtifact


class BinaryMetricsBreakdown(EvalStrictModel):
    """Explicit 2x2 binary classification breakdown."""

    total_count: StrictInt = Field(ge=0)
    tp: StrictInt = Field(ge=0)
    fp: StrictInt = Field(ge=0)
    tn: StrictInt = Field(ge=0)
    fn: StrictInt = Field(ge=0)
    precision: StrictFloat = Field(ge=0.0, le=1.0)
    recall: StrictFloat = Field(ge=0.0, le=1.0)
    f1: StrictFloat = Field(ge=0.0, le=1.0)


EVALUATOR_V1_VERSION = "stage6b_eval_v1"
EVALUATOR_V2_VERSION = "stage6b1_eval_v2"
EVALUATOR_V3_VERSION = "stage6b2_eval_v3"
SUPPORTED_EVALUATOR_VERSIONS = frozenset(
    {EVALUATOR_V1_VERSION, EVALUATOR_V2_VERSION, EVALUATOR_V3_VERSION}
)


class LegacyConfusionMatrixStats(EvalStrictModel):
    """Stage 6B v1 classification summary preserving exact original schema keys."""

    total_fixtures: StrictInt = Field(ge=0)
    resolved_fixtures: StrictInt = Field(ge=0)
    unresolved_fixtures: StrictInt = Field(ge=0)
    unresolved_rate: StrictFloat = Field(ge=0.0, le=1.0)
    tp: StrictInt = Field(ge=0)
    fp: StrictInt = Field(ge=0)
    tn: StrictInt = Field(ge=0)
    fn: StrictInt = Field(ge=0)
    precision: StrictFloat = Field(ge=0.0, le=1.0)
    recall: StrictFloat = Field(ge=0.0, le=1.0)
    f1: StrictFloat = Field(ge=0.0, le=1.0)
    matrix_3x3: dict[str, dict[str, StrictInt]]
    misclassifications: tuple[dict[str, Any], ...] = ()


class ConfusionMatrixStats(EvalStrictModel):
    """Classification metrics distinguishing resolved-only vs strict binary performance."""

    total_fixtures: StrictInt = Field(ge=0)
    resolved_fixtures: StrictInt = Field(ge=0)
    unresolved_fixtures: StrictInt = Field(ge=0)
    unresolved_on_pass_or_fail: StrictInt = Field(ge=0)
    unresolved_rate: StrictFloat = Field(ge=0.0, le=1.0)
    resolved_only: BinaryMetricsBreakdown
    strict_binary: BinaryMetricsBreakdown
    tp: StrictInt = Field(ge=0)
    fp: StrictInt = Field(ge=0)
    tn: StrictInt = Field(ge=0)
    fn: StrictInt = Field(ge=0)
    precision: StrictFloat = Field(ge=0.0, le=1.0)
    recall: StrictFloat = Field(ge=0.0, le=1.0)
    f1: StrictFloat = Field(ge=0.0, le=1.0)
    matrix_3x3: dict[str, dict[str, StrictInt]]
    misclassifications: tuple[dict[str, Any], ...] = ()
