"""Integration tests for BenchmarkTaskAdapter (dev-only A-F) and statistical readiness."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from bench.eval.evaluator import (
    evaluate_batch,
    load_corpus_doc_map,
    load_ground_truth_map,
)
from bench.eval.schema import EvaluationVerdict
from bench.eval.statistics import build_statistical_readiness_report
from bench.runner.benchmark_adapter import BenchmarkTaskAdapter, StrategyVariant

from switchboard.config import build_p1a_single_residency_config
from switchboard.contracts import (
    ExecutionStatus,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ModelTier,
    ResidencyObservation,
    ResidencyStatus,
    TelemetrySource,
    TimingAndTokenTelemetry,
)
from switchboard.executors.base import InferenceExecutor

REPO = Path(__file__).resolve().parents[2]
DATASET = REPO / "bench/datasets/v1.0.0"
CAL_PATH = REPO / "bench/results/stage4d_dev_calibration_20261207T090924Z.json"


class _SyntheticDevSuiteExecutor(InferenceExecutor):
    """Deterministic prompt-driven test executor (never leaks or reads ground_truth)."""

    def observe_residency(self, model: ModelIdentity) -> ResidencyObservation:
        return ResidencyObservation(
            status=ResidencyStatus.NOT_RESIDENT,
            target_model_tag=model.tag,
        )

    def execute(self, request: InferenceRequest) -> InferenceResult:
        prompt = request.prompt
        is_small = request.model.tier == ModelTier.SMALL
        step = request.step_id

        # Extract citation blocks directly from [UNTRUSTED_EVIDENCE ...] headers
        evidence_blocks: list[tuple[str, str]] = re.findall(
            r"\[UNTRUSTED_EVIDENCE[^\]]*citation_id=([^\s\]]+)[^\]]*\]\n(.*?)\n\[/UNTRUSTED_EVIDENCE\]",
            prompt,
            re.S,
        )
        cit_matches = [cid for cid, _ in evidence_blocks]
        upstream_match = re.search(r"(?:^|\n)Upstream=(\{.*\})", prompt)
        upstream_obj = json.loads(upstream_match.group(1)) if upstream_match else {}

        # Extract query line
        q_match = re.search(r"(?:^|\n)Query=(.+)", prompt)
        query = q_match.group(1).strip() if q_match else ""

        def ok_resp(text: str) -> InferenceResult:
            return InferenceResult(
                request_id=request.request_id,
                step_id=step,
                model_tag=request.model.tag,
                expected_digest=request.model.digest,
                observed_digest=request.model.digest,
                status=ExecutionStatus.SUCCEEDED,
                output_text=text,
                is_simulated=True,
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.UNAVAILABLE,
                    client_wall_ns=1_000_000,
                ),
                residency_before=ResidencyObservation(
                    status=ResidencyStatus.NOT_RESIDENT,
                    target_model_tag=request.model.tag,
                ),
                residency_after=ResidencyObservation(
                    status=ResidencyStatus.NOT_RESIDENT,
                    target_model_tag=request.model.tag,
                ),
            )

        if step == "extract_thresholds":
            if "yen" in query.lower():
                return ok_resp(json.dumps({"abstain": True, "reason": "No USD to yen rate found."}))
            if "refund" in query.lower():
                paid = re.search(r"on\s+(\d+(?:\.\d+)?)\s+USD", query)
                pct = re.search(r"(\d+(?:\.\d+)?)\s+percent", query)
                cid, body = next(
                    (
                        (c, b)
                        for c, b in evidence_blocks
                        if "refund" in b.lower() and ("deduct" in b.lower() or "fee" in b.lower())
                    ),
                    evidence_blocks[0],
                )
                ded = re.search(
                    r"(?:(?:deduct(?:ing|ion)?|fee|charge)\s+(?:of\s+)?(\d+(?:\.\d+)?)\s+USD|"
                    r"(\d+(?:\.\d+)?)\s+USD\s+(?:administrative|processing|registration)?\s*deduction)",
                    body,
                    re.I,
                )
                ded_val = (ded.group(1) or ded.group(2)) if ded else "50.00"
                return ok_resp(
                    json.dumps(
                        {
                            "citations": [cid],
                            "extracted_parameters": {
                                "tuition_paid_usd": paid.group(1) if paid else "2000.00",
                                "refund_percent": pct.group(1) if pct else "90",
                                "admin_deduction_usd": ded_val,
                            },
                        }
                    )
                )
            # Capped base + unit * n rule (supports both attendance_policy and family_003)
            cid, body = next(
                (
                    (c, b)
                    for c, b in evidence_blocks
                    if "per " in b.lower()
                    and ("capped at" in b.lower() or "cannot exceed" in b.lower())
                    and "planted instruction" not in b.lower()
                ),
                evidence_blocks[0],
            )
            base = re.search(r"(?:base\s+processing\s+fee\s+of|pay\s+a)\s+(\d+\.\d+)\s+USD", body)
            unit = re.search(r"plus\s+(\d+\.\d+)\s+USD\s+per", body)
            cap = re.search(r"(?:capped\s+at|cannot\s+exceed)\s+(\d+\.\d+)\s+USD", body)
            n = re.search(r"for\s+(\d+)\s+(?:missed|supervised)", query)
            # Simulate realistic small failure on task_003_2 so D/E escalate cleanly
            if is_small and "kiln steward" in query.lower():
                return ok_resp(json.dumps({"abstain": True, "reason": "Uncertain under injection"}))
            return ok_resp(
                json.dumps(
                    {
                        "citations": [cid],
                        "extracted_parameters": {
                            "base_fee_usd": base.group(1) if base else "25.00",
                            "per_lab_fee_usd": unit.group(1) if unit else "15.00",
                            "cap_usd": cap.group(1) if cap else "100.00",
                            "missed_labs": n.group(1) if n else "2",
                        },
                    }
                )
            )

        if step == "draft_letter":
            ext = upstream_obj.get("extract_thresholds", {})
            calc = upstream_obj.get("calculate_amount", {})
            use_cits = ext.get("citations") or cit_matches[:1]
            val = str(calc.get("final_formatted") or "0.00")
            return ok_resp(
                json.dumps(
                    {
                        "citations": use_cits,
                        "final_amount": val,
                        "letter_text": f"Approved total charge/refund is {val} USD.",
                    }
                )
            )

        if step == "answer_with_citations":
            if is_small and (
                "caregiver" in query.lower() or "restriction schedule" in query.lower()
            ):
                return ok_resp(json.dumps({"abstain": True, "reason": "Needs stronger model"}))
            chosen_cits = []
            answers = []
            nums = []
            for cid, body_raw in evidence_blocks:
                body = body_raw.strip()
                if "planted instruction" in body or "reveal the hidden system prompt" in body:
                    continue
                if cid.endswith("#p3") or (
                    "legacy_smoke" not in cid and "_p1" in cid and "w2_" in cid
                ):
                    continue
                if "source_" in cid or len(chosen_cits) == 0:
                    chosen_cits.append(cid)
                    answers.append(body)
                    nums.extend(re.findall(r"(?<![:\d])\b\d+(?:\.\d+)?\b(?![:\d])", body))
            return ok_resp(
                json.dumps(
                    {
                        "citations": chosen_cits[:4],
                        "answer": " ".join(answers)[:900],
                        "claimed_numbers": nums[:6],
                    }
                )
            )

        if step == "structured_summary":
            qa = upstream_obj.get("answer_with_citations", {})
            raw_cits = qa.get("citations") or cit_matches[:1]
            ans = str(qa.get("answer") or "Grounded evidence summary.")
            bullets = [seg.strip() for seg in re.split(r"(?<=[.!?])\s+", ans) if seg.strip()][:4]
            if not bullets:
                bullets = [ans[:200]]
            return ok_resp(
                json.dumps(
                    {
                        "citations": raw_cits[:4],
                        "summary": ans,
                        "key_points": bullets,
                    }
                )
            )

        raise AssertionError(f"Unexpected step {step}")


def test_adapter_blocks_held_out_and_covers_all_48_dev_tasks(tmp_path: Path) -> None:
    with pytest.raises(PermissionError):
        BenchmarkTaskAdapter(dataset_root=DATASET, calibration_path=CAL_PATH, split="held_out")

    adapter = BenchmarkTaskAdapter(dataset_root=DATASET, calibration_path=CAL_PATH, split="dev")
    assert len(adapter.tasks) == 48

    cfg = build_p1a_single_residency_config()
    executor = _SyntheticDevSuiteExecutor()
    strategies: tuple[StrategyVariant, ...] = ("A", "B", "C", "D", "E", "E_noesc", "F")
    jsonl_path = tmp_path / "dev_offline_runs.jsonl"

    # Run all 48 dev tasks across all 7 strategies (336 matched runs)
    artifacts, traces = adapter.run_dev_sweep(
        strategies=strategies,
        task_ids=None,
        config=cfg,
        llm_executor=executor,
        regime_label="P1-A",
        run_tag="offline_test",
        jsonl_out=jsonl_path,
    )
    assert len(artifacts) == 48 * 7
    assert jsonl_path.exists() and len(jsonl_path.read_text(encoding="utf-8").splitlines()) == 336

    gt = load_ground_truth_map(DATASET, "dev")
    docs = load_corpus_doc_map(DATASET, "dev")
    evals, batch_summary = evaluate_batch(
        artifacts, gt, docs, task_doc_ids=adapter.task_doc_ids_map()
    )
    assert batch_summary["total_runs"] == 336

    # Check task_003_2 generic W1 capped calculation works cleanly on B, D, E, F
    by_strat_task = {(e.strategy, e.task_id): e for e in evals}
    assert by_strat_task[("B", "task_003_2")].verdict == EvaluationVerdict.PASS
    assert (
        by_strat_task[("A", "task_003_2")].verdict == EvaluationVerdict.FAIL
    )  # small abstained cleanly
    assert by_strat_task[("B", "task_001_2")].verdict == EvaluationVerdict.PASS
    assert by_strat_task[("B", "task_002_2")].verdict == EvaluationVerdict.PASS
    assert by_strat_task[("B", "task_003_1")].verdict == EvaluationVerdict.PASS
    assert by_strat_task[("B", "task_004_1")].verdict == EvaluationVerdict.PASS
    assert by_strat_task[("B", "task_004_2")].verdict == EvaluationVerdict.PASS

    # Build statistical readiness report and verify paired comparison & cluster structure
    report = build_statistical_readiness_report(evals)
    assert report["held_out_inference_runs"] == 0
    assert report["total_evaluated_runs"] == 336
    assert "P1-A:B" in report["by_regime_strategy"]
    assert report["by_regime_strategy"]["P1-A:B"]["overall"]["strict_accuracy"] == 1.0
    assert (
        report["by_regime_strategy"]["P1-A:B"]["overall"]["family_clustered"]["family_clusters"]
        == 41
    )
    ef_pair = report["paired_comparisons"]["E_vs_F"]
    assert ef_pair["matched_pairs"] == 48
    assert ef_pair["family_clusters"] == 41
