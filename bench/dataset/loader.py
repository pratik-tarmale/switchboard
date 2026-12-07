"Input-only loader; annotations and authoring definitions are never imported."

from __future__ import annotations

import hashlib
from pathlib import Path

from bench.dataset.schema import RuntimeTask, SourceDocument, Split

from switchboard.executors.retrieval import CorpusDocument, FrozenCorpus

ROOT = Path(__file__).resolve().parents[2] / "bench/datasets/v1.0.0"


def load_runtime_inputs(
    split: Split = "dev", *, allow_held_out: bool = False, root: Path = ROOT
) -> tuple[list[RuntimeTask], list[CorpusDocument]]:
    "Explicit held-out access is for static review; it does not authorize inference."
    if split == "held_out" and not allow_held_out:
        raise PermissionError("Held-out inputs are sealed pending preregistration and bench-v1.")
    tasks = [
        RuntimeTask.model_validate_json(s)
        for s in (root / split / "tasks.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    documents = [
        SourceDocument.model_validate_json(s)
        for s in (root / split / "corpus.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    return tasks, [source.document for source in documents]


def router_visible_request(task: RuntimeTask) -> dict[str, object]:
    "Only legitimate user/workflow data; task IDs and labels are not features."
    return {"workflow": task.workflow, "query": task.query}


def development_corpus(
    task: RuntimeTask, documents: list[CorpusDocument], *, root: Path = ROOT
) -> FrozenCorpus:
    """Build only a declared dev task's source scope; held-out activation is deferred."""
    allowed = {
        item.task_id: item
        for item in (
            RuntimeTask.model_validate_json(line)
            for line in (root / "dev/tasks.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    if task.task_id not in allowed or task != allowed[task.task_id]:
        raise PermissionError("Only unchanged declared development tasks can activate a corpus.")
    by_id = {document.doc_id: document for document in documents}
    return FrozenCorpus(
        corpus_id="dataset_" + hashlib.sha256(task.task_id.encode()).hexdigest()[:32],
        corpus_kind="dev_synthetic",
        documents=tuple(by_id[key] for key in task.document_ids),
    )
