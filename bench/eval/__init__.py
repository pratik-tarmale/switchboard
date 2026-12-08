"""Standalone Stage 6B independent evaluation framework."""

from bench.eval.blinded import (
    RUBRIC_VERSION,
    SEMANTIC_RUBRIC_DEFINITION,
    BlindedAnnotationItem,
    BlindedKeyEntry,
    HumanAnnotationRecord,
    ReconciledAdjudication,
    export_blinded_bundle,
    make_blind_id,
    reconcile_human_annotations,
)
from bench.eval.evaluator import (
    evaluate_batch,
    evaluate_ground_truth_calculation,
    evaluate_single_run,
    load_corpus_doc_map,
    load_ground_truth_map,
)
from bench.eval.schema import (
    BenchmarkRunArtifact,
    BinaryMetricsBreakdown,
    ConfusionMatrixStats,
    CorrectnessDimensions,
    DimensionCheck,
    EvaluatedTaskResult,
    EvaluationFailureMode,
    EvaluationVerdict,
    FixtureCase,
)
from bench.eval.statistics import build_statistical_readiness_report

__all__ = [
    "BenchmarkRunArtifact",
    "BinaryMetricsBreakdown",
    "BlindedAnnotationItem",
    "BlindedKeyEntry",
    "ConfusionMatrixStats",
    "CorrectnessDimensions",
    "DimensionCheck",
    "EvaluatedTaskResult",
    "EvaluationFailureMode",
    "EvaluationVerdict",
    "FixtureCase",
    "HumanAnnotationRecord",
    "RUBRIC_VERSION",
    "ReconciledAdjudication",
    "SEMANTIC_RUBRIC_DEFINITION",
    "build_statistical_readiness_report",
    "evaluate_batch",
    "evaluate_ground_truth_calculation",
    "evaluate_single_run",
    "export_blinded_bundle",
    "load_corpus_doc_map",
    "load_ground_truth_map",
    "make_blind_id",
    "reconcile_human_annotations",
]
