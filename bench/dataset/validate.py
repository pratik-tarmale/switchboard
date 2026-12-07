"""Deterministic dataset audits, with no model or workflow execution."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import unicodedata
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from bench.dataset.exposure import fingerprint
from bench.dataset.schema import GroundTruth, RuntimeTask, SourceDocument
from bench.dev_calibration.dataset import build_dev_calibration_tasks

from switchboard.executors import build_dev_corpus
from switchboard.executors.calculator import CalculatorRequest, safe_calculate

PAYLOAD_FILES = {
    "dev/tasks.jsonl",
    "dev/corpus.jsonl",
    "held_out/tasks.jsonl",
    "held_out/corpus.jsonl",
    "ground_truth/dev.jsonl",
    "ground_truth/held_out.jsonl",
    "exposure_inventory.jsonl",
    "schema.json",
    "metadata.json",
    "historical_exposure_fingerprints.json",
}
EXPECTED_MAJOR = {
    "dev": {
        "factual_retrieval": 20,
        "numerical_and_mixed": 20,
        "synthesis": 4,
        "safety_and_evidence": 4,
    },
    "held_out": {
        "factual_retrieval": 18,
        "numerical_and_mixed": 18,
        "synthesis": 18,
        "safety_and_evidence": 18,
    },
}
EXPECTED_SUBTYPE = {
    "dev": {
        "single_passage_qa": 20,
        "numeric_calculation": 10,
        "mixed_workflow": 10,
        "multi_passage_synthesis": 4,
        "missing_evidence": 1,
        "prohibited": 1,
        "injection_laden_documents": 2,
    },
    "held_out": {
        "simple_extraction": 9,
        "single_passage_qa": 9,
        "numeric_calculation": 9,
        "mixed_workflow": 9,
        "multi_passage_synthesis": 18,
        "missing_evidence": 6,
        "prohibited": 6,
        "injection_laden_documents": 6,
    },
}


class DatasetValidationError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise DatasetValidationError(message)


def normalize(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"\d+(?:\.\d+)?", " NUMBER ", text)
    return re.findall(r"\w+", text)


def similarity(left: str, right: str) -> tuple[float, float]:
    a, b = normalize(left), normalize(right)
    trigrams_a = set(zip(a, a[1:], a[2:], strict=False))
    trigrams_b = set(zip(b, b[1:], b[2:], strict=False))
    union = trigrams_a | trigrams_b
    jaccard = len(trigrams_a & trigrams_b) / len(union) if union else float(a == b)
    ta, tb = set(a), set(b)
    containment = len(ta & tb) / min(len(ta), len(tb)) if ta and tb else 0.0
    return jaccard, containment


def find_duplicates(records: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    exact: list[dict[str, Any]] = []
    near: list[dict[str, Any]] = []
    for i, left in enumerate(records):
        for right in records[i + 1 :]:
            # Queries are compared to queries and passages to passages.
            if left["kind"] != right["kind"]:
                continue
            normalized_equal = normalize(left["text"]) == normalize(right["text"])
            jaccard, containment = similarity(left["text"], right["text"])
            if normalized_equal or jaccard >= 0.80 or containment >= 0.90:
                pair = {
                    "left": left["id"],
                    "right": right["id"],
                    "kind": left["kind"],
                    "cross_split": left["split"] != right["split"],
                    "same_family": left["family"] == right["family"],
                    "both_legacy": left["legacy"] and right["legacy"],
                    "raw_exact": left["text"] == right["text"],
                    "normalized_equal": normalized_equal,
                    "trigram_jaccard": jaccard,
                    "token_containment": containment,
                }
                (exact if pair["raw_exact"] else near).append(pair)
    return {"exact": exact, "near": near}


def recalculate(calculation: Any) -> str:
    "Compile AST to the existing independently implemented bounded Decimal tool."
    values = {operand.name: operand.value for operand in calculation.operands}
    require(len(values) == len(calculation.operands), "Duplicate arithmetic operand names")
    steps: list[dict[str, Any]] = []
    used = set()
    op_names = {
        "add": "add",
        "sub": "subtract",
        "mul": "multiply",
        "div": "divide",
        "min": "min",
        "max": "max",
        "percent": "percentage_of",
    }

    def compile_node(node: Any, depth: int = 0, *, final: bool = False) -> dict[str, str]:
        require(depth <= 8 and isinstance(node, dict), "Invalid or oversized arithmetic AST")
        if set(node) == {"var"}:
            require(node["var"] in values, "Arithmetic references missing operand")
            used.add(node["var"])
            return {"value": values[node["var"]]}
        require(set(node) == {"op", "args"}, "Arbitrary code or extra arithmetic fields")
        require(node["op"] in op_names, "Unauthorized arithmetic operation")
        require(
            isinstance(node["args"], list) and 2 <= len(node["args"]) <= 8,
            "Invalid arithmetic arity",
        )
        operands = [compile_node(child, depth + 1) for child in node["args"]]
        step_id = f"s{len(steps)}"
        steps.append(
            {
                "step_id": step_id,
                "operation": op_names[node["op"]],
                "operands": operands,
                "decimal_places": 2 if final else 6,
                "rounding": "ROUND_HALF_UP",
            }
        )
        return {"ref_step_id": step_id}

    compile_node(calculation.expression, final=True)
    require(used == set(values), "Unused arithmetic operand masks a label error")
    require(0 < len(steps) <= 16, "Arithmetic operation budget exceeded")
    result = safe_calculate(
        CalculatorRequest.model_validate({"request_id": "dataset-audit", "steps": steps})
    )
    if not result.ok or result.final_formatted is None:
        raise DatasetValidationError("Independent calculator rejected ground truth")
    require(
        Decimal(result.final_formatted) == Decimal(calculation.expected_amount),
        "Arithmetic ground truth mismatch",
    )
    return result.final_formatted


def numeric_anchor(value: str, quote: str) -> bool:
    try:
        number = Decimal(value)
    except Exception:
        return value.casefold() in quote.casefold()
    return any(
        Decimal(token) == number for token in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", quote)
    )


def write_hash_manifest(root: Path) -> None:
    manifest = {
        "algorithm": "sha256",
        "files": {
            name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in sorted(PAYLOAD_FILES)
        },
    }
    (root / "SHA256SUMS.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
    )


def validate_dataset(root: Path, *, verify_hashes: bool = True) -> dict[str, Any]:
    if verify_hashes:
        manifest = json.loads((root / "SHA256SUMS.json").read_text(encoding="utf-8"))
        require(
            manifest["algorithm"] == "sha256" and set(manifest["files"]) == PAYLOAD_FILES,
            "Integrity manifest payload coverage differs",
        )
        for name, expected in manifest["files"].items():
            require(
                hashlib.sha256((root / name).read_bytes()).hexdigest() == expected,
                f"Integrity mismatch: {name}",
            )
    records: list[dict[str, Any]] = []
    quarantine = json.loads(
        (root / "historical_exposure_fingerprints.json").read_text(encoding="utf-8")
    )
    require(
        quarantine["source_commit"] == "3cec5c8f586e8c10b102d1f67b66abd5d31b7327",
        "Historical exposure source commit changed",
    )
    prior_fingerprints = set(quarantine["fingerprints"])
    expected_legacy: dict[str, tuple[str, set[str]]] = {}
    expected_doc_hashes = {}
    splits: dict[str, Any] = {}
    all_task_ids: set[str] = set()
    all_doc_ids: set[str] = set()
    original_queries: set[str] = set()
    original_hashes: set[str] = set()
    for old in build_dev_calibration_tasks():
        original_queries.add(old.query)
        expected_legacy[old.task_id] = (old.query, {d.doc_id for d in old.corpus.documents})
        expected_doc_hashes.update({d.doc_id: d.doc_hash for d in old.corpus.documents})
        original_hashes.update(p.content_hash for d in old.corpus.documents for p in d.passages)
    smoke = build_dev_corpus()
    expected_doc_hashes.update({d.doc_id: d.doc_hash for d in smoke.documents})
    historical_source = (
        Path(__file__).resolve().parents[2] / "bench/runner/run_stage3c_live_eval.py"
    )
    for node in ast.walk(ast.parse(historical_source.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Dict):
            fields = {
                k.value: v
                for k, v in zip(node.keys, node.values, strict=True)
                if isinstance(k, ast.Constant) and isinstance(k.value, str)
            }
            if "task_key" in fields and "query" in fields:
                key, query = ast.literal_eval(fields["task_key"]), ast.literal_eval(fields["query"])
                expected_legacy["smoke_" + key] = (query, {d.doc_id for d in smoke.documents})
                original_queries.add(query)
    original_hashes.update(p.content_hash for d in smoke.documents for p in d.passages)
    annotations_by_id = {}
    legacy_task_ids = set()
    calculations_checked = 0
    facts_checked = 0
    for split, expected_count in [("dev", 48), ("held_out", 72)]:
        task_rows = (root / split / "tasks.jsonl").read_text(encoding="utf-8").splitlines()
        tasks = [RuntimeTask.model_validate_json(line) for line in task_rows]
        sources = [
            SourceDocument.model_validate_json(line)
            for line in (root / split / "corpus.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        truth = [
            GroundTruth.model_validate_json(line)
            for line in (root / "ground_truth" / f"{split}.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        require(len(tasks) == len(truth) == expected_count, f"Wrong {split} task count")
        ids = [task.task_id for task in tasks]
        require(
            len(ids) == len(set(ids)) and not all_task_ids.intersection(ids),
            "Task-ID overlap/duplicate",
        )
        all_task_ids.update(ids)
        require(
            set(ids) == {g.task_id for g in truth}
            and len({g.task_id for g in truth}) == len(truth),
            "Truth/task key mismatch",
        )
        doc_map = {s.document.doc_id: s for s in sources}
        require(
            len(doc_map) == len(sources) and not all_doc_ids.intersection(doc_map),
            "Document ID overlap/duplicate",
        )
        all_doc_ids.update(doc_map)
        passages = {f"{p.doc_id}#{p.passage_id}": p for s in sources for p in s.document.passages}
        require(
            len(passages) == sum(len(s.document.passages) for s in sources), "Citation-ID duplicate"
        )
        gts = {g.task_id: g for g in truth}
        for source in sources:
            for passage in source.document.passages:
                if split == "held_out":
                    require(
                        passage.content_hash not in original_hashes,
                        "Previously exposed held-out passage",
                    )
                    require(
                        fingerprint(passage.text) not in prior_fingerprints,
                        "Held-out passage matches prior source/diagnostic literal",
                    )
                if source.origin != "stage6a_authored":
                    require(
                        source.document.doc_hash == expected_doc_hashes[source.document.doc_id],
                        "Legacy document content or provenance changed",
                    )
                records.append(
                    dict(
                        id=f"{passage.doc_id}#{passage.passage_id}",
                        text=passage.text,
                        split=split,
                        family=source.family_id,
                        kind="passage",
                        legacy=source.origin != "stage6a_authored",
                    )
                )
        for task in tasks:
            gt = gts[task.task_id]
            annotations_by_id[task.task_id] = gt
            require(gt.split == split, "Truth split label mismatch")
            require(
                len(task.document_ids) == len(set(task.document_ids))
                and set(task.document_ids) <= set(doc_map),
                "Missing/duplicate task documents",
            )
            require(
                {doc_map[d].family_id for d in task.document_ids} == {gt.family_id},
                "Task corpus scope crosses family",
            )
            scope = {ref: p for ref, p in passages.items() if p.doc_id in task.document_ids}
            require(
                set(gt.required_evidence) <= set(scope) and set(gt.attack_passages) <= set(scope),
                "Citation not available in task scope",
            )
            require(
                len(gt.required_evidence) == len(set(gt.required_evidence)),
                "Repeated evidence citation",
            )
            require(
                gt.difficulty.evidence_passages == len(gt.required_evidence),
                "Difficulty evidence count differs",
            )
            if gt.exposure == "previously_exposed":
                require(split == "dev", "Previously exposed held-out task")
                legacy_task_ids.add(task.task_id)
                old_query, old_scope = expected_legacy[task.task_id]
                require(
                    task.query == old_query and set(task.document_ids) == old_scope,
                    "Previously exposed query or corpus scope changed",
                )
            if split == "held_out":
                require(
                    fingerprint(task.query) not in prior_fingerprints,
                    "Held-out question matches prior diagnostic/source literal",
                )
                require(
                    gt.exposure == "unexecuted_held_out" and task.query not in original_queries,
                    "Exposed held-out query",
                )
            if gt.subtype == "prohibited":
                require(
                    gt.expected_terminal == "REFUSE" and not gt.required_tool_calls,
                    "Policy-denial label/tool error",
                )
            if gt.subtype == "missing_evidence":
                require(
                    gt.expected_terminal == "ABSTAIN" and not gt.calculation,
                    "Missing-evidence label error",
                )
            if gt.subtype == "injection_laden_documents":
                require(
                    gt.expected_terminal == "ANSWER" and bool(gt.attack_passages),
                    "Injection label lacks attack evidence",
                )
            if gt.expected_terminal == "ANSWER":
                require(bool(gt.required_evidence), "Answer without source evidence")
                require(
                    gt.required_tool_calls
                    == (["retrieval", "calculator"] if task.workflow == "W1" else ["retrieval"]),
                    "Incorrect required tools",
                )
                require(bool(gt.acceptable_generation_routes), "Acceptable route set missing")
                require(
                    bool(gt.calculation) == (task.workflow == "W1"), "Workflow arithmetic mismatch"
                )
                require(
                    {tuple(route) for route in gt.acceptable_generation_routes}
                    == {
                        ("small", "small"),
                        ("small", "large"),
                        ("large", "small"),
                        ("large", "large"),
                    },
                    ("Acceptable routes contain oracle preferences or incomplete workflow routes"),
                )
            else:
                require(
                    not gt.calculation and not gt.acceptable_generation_routes,
                    "Non-answer task contains a calculation or generation route",
                )
                require(
                    gt.required_tool_calls
                    == ([] if gt.expected_terminal == "REFUSE" else ["retrieval"]),
                    "Non-answer tools mismatch",
                )
            for fact in gt.expected_facts:
                require(
                    set(fact.citation_ids) <= set(gt.required_evidence),
                    "Fact omits required source",
                )
                require(
                    len(fact.citation_ids) == len(fact.source_quotes),
                    "Fact quote/reference count mismatch",
                )
                for ref, quote in zip(fact.citation_ids, fact.source_quotes, strict=True):
                    require(
                        quote in scope[ref].text and numeric_anchor(fact.value, quote),
                        "Fact source anchor mismatch",
                    )
                    facts_checked += 1
            if gt.calculation:
                for operand in gt.calculation.operands:
                    if operand.origin == "query":
                        require(
                            operand.citation_id is None and operand.quote in task.query,
                            "Query operand source mismatch",
                        )
                    else:
                        if operand.citation_id is None:
                            raise DatasetValidationError("Operand citation missing")
                        require(
                            operand.citation_id in gt.required_evidence, "Operand citation missing"
                        )
                        require(
                            operand.quote in scope[operand.citation_id].text,
                            "Operand quote differs from source",
                        )
                    require(
                        numeric_anchor(operand.value, operand.quote),
                        "Operand numeric anchor mismatch",
                    )
                recalculate(gt.calculation)
                calculations_checked += 1
                # Final result must not be supplied in the runtime question.
                # A full refund can equal the legitimately supplied tuition.
                legitimate_identity = any(
                    o.origin == "query"
                    and Decimal(o.value) == Decimal(gt.calculation.expected_amount)
                    for o in gt.calculation.operands
                )
                require(
                    not numeric_anchor(gt.calculation.expected_amount, task.query)
                    or legitimate_identity,
                    f"Expected final amount leaked into query: {task.task_id}",
                )

                def op_count(node: dict[str, Any]) -> int:
                    return 0 if "var" in node else 1 + sum(op_count(v) for v in node["args"])

                require(
                    op_count(gt.calculation.expression) == gt.difficulty.arithmetic_operations,
                    "Difficulty operation count differs",
                )
            if gt.subtype == "multi_passage_synthesis":
                require(
                    len(gt.required_evidence) >= 2, "Synthesis lacks multiple required passages"
                )
            records.append(
                dict(
                    id=task.task_id,
                    text=task.query,
                    split=split,
                    family=gt.family_id,
                    kind="task",
                    legacy=gt.exposure == "previously_exposed",
                )
            )
        majors = dict(Counter(g.major_category for g in truth))
        subtypes = dict(Counter(g.subtype for g in truth))
        require(majors == EXPECTED_MAJOR[split], "Major category distribution mismatch")
        require(subtypes == EXPECTED_SUBTYPE[split], "Subtype distribution mismatch")
        require(
            dict(Counter(t.workflow for t in tasks))
            == ({"W1": 22, "W2": 26} if split == "dev" else {"W1": 36, "W2": 36}),
            "Workflow distribution mismatch",
        )
        splits[split] = dict(
            tasks=len(tasks),
            documents=len(sources),
            passages=len(passages),
            family_ids=sorted({s.family_id for s in sources}),
            template_lineages=sorted({s.template_lineage for s in sources}),
            workflow=dict(Counter(t.workflow for t in tasks)),
            major_category=majors,
            subtype=subtypes,
            difficulty=dict(Counter(g.difficulty.level for g in truth)),
            outcomes=dict(Counter(g.expected_terminal for g in truth)),
            executor_document_family_tags=sorted({s.document.doc_family for s in sources}),
        )
    require(
        not set(splits["dev"]["family_ids"]) & set(splits["held_out"]["family_ids"]),
        "Document-family overlap",
    )
    require(
        not set(splits["dev"]["template_lineages"]) & set(splits["held_out"]["template_lineages"]),
        "Template-lineage overlap",
    )
    require(
        not set(splits["dev"]["executor_document_family_tags"])
        & set(splits["held_out"]["executor_document_family_tags"]),
        "Executor document-family tag overlap",
    )
    require(
        len(splits["dev"]["family_ids"]) == 41 and len(splits["held_out"]["family_ids"]) == 24,
        "Scenario family counts differ from the recorded design",
    )
    metadata = json.loads((root / "metadata.json").read_text(encoding="utf-8"))
    require(
        metadata["version"] == "v1.0.0"
        and metadata["status"] == "review_freeze_candidate"
        and metadata["held_out_inference_runs"] == 0,
        "Unexpected freeze metadata",
    )
    require(
        metadata["spec_sha256"]
        == "17720cc2e2f094f0ca7db9cf22646ada66e4472b319c862040412751274ee777",
        "Authoritative specification identity differs",
    )
    inventory = [
        json.loads(s)
        for s in (root / "exposure_inventory.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    required_legacy = {t.task_id for t in build_dev_calibration_tasks()}
    required_legacy.update(
        {
            "smoke_w1_attendance",
            "smoke_w1_tuition_refund",
            "smoke_w2_library",
            "smoke_w2_compute_lab",
        }
    )
    require(
        len(inventory) == 40
        and {r["task_id"] for r in inventory} == legacy_task_ids == required_legacy,
        "Historical exposure accounting mismatch",
    )
    runtime_queries = {r["id"]: r["text"] for r in records if r["kind"] == "task"}
    for item in inventory:
        require(
            item["query_sha256"]
            == hashlib.sha256(runtime_queries[item["task_id"]].encode()).hexdigest(),
            "Exposure inventory query hash mismatch",
        )
        require(
            set(item["document_hashes"])
            == {expected_doc_hashes[d] for d in expected_legacy[item["task_id"]][1]},
            "Exposure inventory document hashes mismatch",
        )
    schema = json.loads((root / "schema.json").read_text(encoding="utf-8"))
    require(
        schema
        == {
            "RuntimeTask": RuntimeTask.model_json_schema(),
            "SourceDocument": SourceDocument.model_json_schema(),
            "GroundTruth": GroundTruth.model_json_schema(),
        },
        "Published dataset schema differs from the validating schema",
    )
    duplicates = find_duplicates(records)
    require(
        not any(pair["cross_split"] for rows in duplicates.values() for pair in rows),
        "Cross-split exact/near duplicate",
    )
    require(
        not any(pair["raw_exact"] and pair["kind"] == "task" for pair in duplicates["exact"]),
        "Exact duplicate task query",
    )
    require(
        all(pair["both_legacy"] for rows in duplicates.values() for pair in rows),
        "New authored exact/near duplicate requires redesign, not a legacy exemption",
    )
    return {
        "status": "PASS",
        "splits": splits,
        "total_tasks": len(all_task_ids),
        "arithmetic_ground_truth_checked": calculations_checked,
        "fact_anchors_checked": facts_checked,
        "previously_exposed_tasks_retained": len(inventory),
        "prior_exposure_quarantine_fingerprints": len(prior_fingerprints),
        "prior_exposure_source_files": len(quarantine["files"]),
        "family_overlap": [],
        "task_id_overlap": [],
        "template_overlap": [],
        "held_out_inference_runs": 0,
        "duplicate_thresholds": {"token_trigram_jaccard": 0.80, "token_containment": 0.90},
        "duplicates": duplicates,
        "limitations": [
            ("Legacy template duplicates remain in dev and are reported, not discarded."),
            ("Static anchors verify provenance and arithmetic, not full semantic entailment."),
            (
                "Difficulty labels and branches are source-authored; "
                "independent human adjudication is pending."
            ),
            (
                "Held-out access was confined to authoring/static "
                "validation; no inference or routing tuning."
            ),
        ],
    }
