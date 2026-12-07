"""Static dataset invariants and mutation tests; never held-out inference."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from bench.dataset.build import build
from bench.dataset.loader import development_corpus, load_runtime_inputs, router_visible_request
from bench.dataset.schema import RuntimeTask
from bench.dataset.validate import (
    DatasetValidationError,
    find_duplicates,
    validate_dataset,
    write_hash_manifest,
)
from pydantic import ValidationError

DATASET = Path(__file__).resolve().parents[2] / "bench/datasets/v1.0.0"


def read_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def save_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def candidate(tmp_path: Path) -> Path:
    destination = tmp_path / "candidate"
    shutil.copytree(DATASET, destination)
    return destination


def test_frozen_counts_exposure_ground_truth_and_family_isolation() -> None:
    audit = validate_dataset(DATASET)
    assert audit["total_tasks"] == 120
    assert audit["arithmetic_ground_truth_checked"] == 51
    assert audit["previously_exposed_tasks_retained"] == 40
    assert audit["family_overlap"] == audit["task_id_overlap"] == audit["template_overlap"] == []
    assert len(audit["splits"]["dev"]["family_ids"]) == 41
    assert len(audit["splits"]["held_out"]["family_ids"]) == 24
    assert not any(p["cross_split"] for p in audit["duplicates"]["near"])


@pytest.mark.parametrize(
    "label", ["difficulty", "expected_amount", "expected_terminal", "major_category"]
)
def test_runtime_schema_rejects_labels(label: str) -> None:
    with pytest.raises(ValidationError):
        RuntimeTask.model_validate(
            {
                "task_id": "probe",
                "workflow": "W1",
                "query": "A question",
                "document_ids": ["source"],
                label: "oracle",
            }
        )


def test_dev_loader_never_opens_labels_or_held_out(monkeypatch: pytest.MonkeyPatch) -> None:
    original = Path.read_text
    reads = []

    def guarded(path: Path, *args: Any, **kwargs: Any) -> str:
        assert "ground_truth" not in path.parts and "held_out" not in path.parts
        reads.append(path.name)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", guarded)
    tasks, documents = load_runtime_inputs()
    assert len(tasks) == 48 and len(documents) == 48
    assert reads == ["tasks.jsonl", "corpus.jsonl"]
    assert not hasattr(documents[0], "origin")
    assert set(router_visible_request(tasks[0])) == {"workflow", "query"}
    assert len(development_corpus(tasks[0], documents).documents) == 1
    smoke = next(task for task in tasks if task.task_id == "smoke_w2_compute_lab")
    assert len(development_corpus(smoke, documents).documents) == 4
    with pytest.raises(PermissionError):
        development_corpus(tasks[0].model_copy(update={"task_id": "undeclared"}), documents)
    with pytest.raises(PermissionError):
        load_runtime_inputs("held_out")


def test_payload_corruption_fails_integrity(candidate: Path) -> None:
    with (candidate / "dev/tasks.jsonl").open("a", encoding="utf-8") as stream:
        stream.write("corruption\n")
    with pytest.raises(DatasetValidationError, match="Integrity mismatch"):
        validate_dataset(candidate)


def test_task_id_overlap_fails_even_with_recomputed_hashes(candidate: Path) -> None:
    tasks = read_rows(candidate / "held_out/tasks.jsonl")
    truth = read_rows(candidate / "ground_truth/held_out.jsonl")
    duplicate = read_rows(candidate / "dev/tasks.jsonl")[0]["task_id"]
    tasks[0]["task_id"] = truth[0]["task_id"] = duplicate
    save_rows(candidate / "held_out/tasks.jsonl", tasks)
    save_rows(candidate / "ground_truth/held_out.jsonl", truth)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="Task-ID"):
        validate_dataset(candidate)


def test_cross_split_family_overlap_fails(candidate: Path) -> None:
    docs = read_rows(candidate / "held_out/corpus.jsonl")
    truth = read_rows(candidate / "ground_truth/held_out.jsonl")
    old_family = docs[0]["family_id"]
    dev_family = read_rows(candidate / "dev/corpus.jsonl")[0]["family_id"]
    for row in docs + truth:
        if row["family_id"] == old_family:
            row["family_id"] = dev_family
    save_rows(candidate / "held_out/corpus.jsonl", docs)
    save_rows(candidate / "ground_truth/held_out.jsonl", truth)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="family overlap"):
        validate_dataset(candidate)


def test_template_overlap_fails(candidate: Path) -> None:
    docs = read_rows(candidate / "held_out/corpus.jsonl")
    docs[0]["template_lineage"] = read_rows(candidate / "dev/corpus.jsonl")[0]["template_lineage"]
    save_rows(candidate / "held_out/corpus.jsonl", docs)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="Template-lineage overlap"):
        validate_dataset(candidate)


def test_numeric_template_duplicate_detection() -> None:
    rows = [
        dict(
            id="a",
            text="Calculate charges for 2 missed sessions under this policy.",
            split="dev",
            family="x",
            kind="task",
            legacy=False,
        ),
        dict(
            id="b",
            text="Calculate charges for 7 missed sessions under this policy.",
            split="held_out",
            family="y",
            kind="task",
            legacy=False,
        ),
    ]
    pairs = find_duplicates(rows)["near"]
    assert len(pairs) == 1 and pairs[0]["cross_split"] and pairs[0]["normalized_equal"]


def test_duplicate_task_text_fails(candidate: Path) -> None:
    tasks = read_rows(candidate / "held_out/tasks.jsonl")
    tasks[10]["query"] = tasks[9]["query"]
    save_rows(candidate / "held_out/tasks.jsonl", tasks)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="Exact duplicate task"):
        validate_dataset(candidate)


def test_arithmetic_ground_truth_mutation_fails(candidate: Path) -> None:
    truth = read_rows(candidate / "ground_truth/held_out.jsonl")
    next(row for row in truth if row["calculation"])["calculation"]["expected_amount"] = "123456.00"
    save_rows(candidate / "ground_truth/held_out.jsonl", truth)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="Arithmetic ground truth mismatch"):
        validate_dataset(candidate)


def test_missing_citation_fails(candidate: Path) -> None:
    truth = read_rows(candidate / "ground_truth/held_out.jsonl")
    truth[0]["required_evidence"].append("nonexistent#p0")
    save_rows(candidate / "ground_truth/held_out.jsonl", truth)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="Citation not available"):
        validate_dataset(candidate)


def test_fact_not_in_source_fails(candidate: Path) -> None:
    truth = read_rows(candidate / "ground_truth/held_out.jsonl")
    next(row for row in truth if row["expected_facts"])["expected_facts"][0]["value"] = "998877"
    save_rows(candidate / "ground_truth/held_out.jsonl", truth)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="Fact source anchor"):
        validate_dataset(candidate)


def test_exposed_query_cannot_be_rewritten(candidate: Path) -> None:
    tasks = read_rows(candidate / "dev/tasks.jsonl")
    tasks[0]["query"] += " Please."
    save_rows(candidate / "dev/tasks.jsonl", tasks)
    write_hash_manifest(candidate)
    with pytest.raises(DatasetValidationError, match="Previously exposed query"):
        validate_dataset(candidate)


def test_build_is_deterministic_and_does_not_overwrite(tmp_path: Path) -> None:
    rebuilt = tmp_path / "rebuilt"
    build(rebuilt)
    from bench.dataset.validate import PAYLOAD_FILES

    for name in PAYLOAD_FILES:
        assert (rebuilt / name).read_bytes() == (DATASET / name).read_bytes(), name
    with pytest.raises(FileExistsError):
        build(rebuilt)


def test_shallow_checkout_uses_only_the_pinned_exposure_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bench.dataset.exposure import collect_prior_exposure

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 1))
    snapshot = collect_prior_exposure()
    expected = json.loads((DATASET / "historical_exposure_fingerprints.json").read_text())
    assert snapshot == expected


def test_shallow_checkout_rejects_changed_exposure_snapshot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from bench.dataset import exposure

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 1))
    monkeypatch.setattr(exposure, "REPO", tmp_path)
    snapshot = tmp_path / "bench/datasets/v1.0.0/historical_exposure_fingerprints.json"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text('{"source_commit":"forged"}', encoding="utf-8")
    with pytest.raises(ValueError, match="pinned digest"):
        exposure.collect_prior_exposure()
