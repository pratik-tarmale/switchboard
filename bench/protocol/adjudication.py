"""Actionable blinded sampling and provenance-preserving human annotation reconciliation."""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from bench.eval.blinded import (
    BlindedKeyEntry,
    export_blinded_bundle,
    import_human_annotations,
    reconcile_human_annotations,
)
from bench.eval.schema import BenchmarkRunArtifact, EvaluatedTaskResult
from bench.protocol.manifest import identity, sha

from switchboard.executors.retrieval import CorpusDocument


def export(
    artifacts: list[BenchmarkRunArtifact],
    evaluations: list[EvaluatedTaskResult],
    docs: dict[str, CorpusDocument],
    scope: dict[str, list[str]],
    output: Path,
) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError("Blinded exports are immutable; choose a new versioned destination")
    buckets: dict[tuple[str | None, str | None, str, str], list[EvaluatedTaskResult]] = defaultdict(
        list
    )
    selected = {e.run_id for e in evaluations if e.unresolved_semantic}
    for e in evaluations:
        buckets[e.strategy, e.regime, e.major_category, e.difficulty_level].append(e)
    for bucket in buckets.values():
        selected.add(
            min(bucket, key=lambda e: identity({"sample_seed": 628, "run_id": e.run_id})).run_id
        )
    return export_blinded_bundle(
        artifacts=[a for a in artifacts if a.run_id in selected],
        evaluations=[e for e in evaluations if e.run_id in selected],
        corpus_docs=docs,
        task_doc_ids=scope,
        output_dir=output,
        salt="switchboard_bench_v1_blinded_628",
    )


def reconcile(paths: list[Path], key_path: Path) -> dict[str, Any]:
    annotations = [r for p in paths for r in import_human_annotations(p)]
    for row in annotations:
        stamp = datetime.fromisoformat(row.timestamp_utc.replace("Z", "+00:00"))
        offset = stamp.utcoffset()
        if offset is None or offset.total_seconds() != 0:
            raise ValueError("Human review timestamps must be explicit UTC")
    keys = [BlindedKeyEntry.model_validate(r) for r in json.loads(key_path.read_text())]
    resolved, stats = reconcile_human_annotations(annotations=annotations, key_entries=keys)
    return {
        "summary": stats,
        "annotations_sha256": {str(p): sha(p) for p in paths},
        "key_sha256": sha(key_path),
        "identity_provenance": "reviewer IDs are self-attested; not biometric/authenticated",
        "usable_dual_review": [
            r.model_dump(mode="json")
            for r in resolved
            if r.status in ("AGREED", "TIEBREAK_RESOLVED")
        ],
        "pending_or_single_review": [
            r.model_dump(mode="json")
            for r in resolved
            if r.status not in ("AGREED", "TIEBREAK_RESOLVED")
        ],
        "unannotated_items": len(keys) - len(resolved),
        "primary_scores_modified": False,
    }
