"""Durable base-only benchmark supervisor. Never retries a failed child controller."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from bench.eval.evaluator import load_corpus_doc_map, load_ground_truth_map  # noqa: E402
from bench.eval.schema import BenchmarkRunArtifact  # noqa: E402
from bench.protocol.evaluation import evaluate  # noqa: E402
from bench.protocol.execution import resources  # noqa: E402
from bench.protocol.journal import Journal, append_event, read_event_prefix  # noqa: E402
from bench.protocol.manifest import (  # noqa: E402
    DATASET,
    FROZEN,
    base_plan,
    config,
    identity,
    require_reviewed_tag,
    rows,
    sha,
)
from bench.runner.run_stage3c_live_eval import _unload_approved_models  # noqa: E402

from switchboard.config import build_p1a_single_residency_config  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
)
from switchboard.storage.sqlite import SQLiteCheckpointStore  # noqa: E402

BASE = ROOT / "bench/results/stage6d"
OUTPUT = BASE / "base"
BASE_BATCH_SIZE = 72  # Twelve complete six-strategy blocks; no mid-block batch boundary.


def save_new(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def cleanup() -> dict[str, Any]:
    cfg = build_p1a_single_residency_config()
    admin = OllamaHttpTransport(OllamaTransportConfig(base_url=cfg.ollama_base_url))
    try:
        return _unload_approved_models(admin, (cfg.small_model.tag, cfg.large_model.tag))
    finally:
        admin.close()


def snapshot() -> dict[str, Any]:
    r = resources(simulated=False)
    thermal = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=temperature.gpu,clocks_event_reasons.hw_thermal_slowdown",
            "--format=csv,noheader,nounits",
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    return {
        "resources": r,
        "disk_free_bytes": shutil.disk_usage(ROOT).free,
        "gpu_thermal_query": {
            "exit_code": thermal.returncode,
            "stdout": thermal.stdout,
            "stderr": thermal.stderr,
        },
    }


def unsafe(sample: dict[str, Any], *, cold: bool) -> bool:
    ram, vram = sample["resources"]["ram"], sample["resources"]["vram"]
    # Original cold admission/warm resource floors, never relaxed for any strategy.
    return (
        ram["avail_bytes"] is None
        or vram["free_mib"] is None
        or ram["avail_bytes"] < (1536 if cold else 1024) * 1024**2
        or vram["free_mib"] < (4850 if cold else 256)
        or sample["disk_free_bytes"] < 8 * 1024**3
        or (
            sample["gpu_thermal_query"]["exit_code"] == 0
            and "active" in sample["gpu_thermal_query"]["stdout"].lower().replace("not active", "")
        )
    )


def verify_and_score(*, persist_scores: bool = True) -> dict[str, Any]:
    require_reviewed_tag()
    plan = base_plan(rows(FROZEN / "runs.jsonl"))
    expected = {c["run_id"]: c for c in plan}
    journal = Journal(OUTPUT, identity({"config": config(), "live": True}))
    records = journal.verify()
    assert len(expected) == 2592
    assert len(records) == len({r["cell"]["run_id"] for r in records})
    truth = load_ground_truth_map(DATASET, "held_out", allow_held_out=True)
    docs = load_corpus_doc_map(DATASET, "held_out", allow_held_out=True)
    tasks = {r["task_id"]: r for r in rows(DATASET / "held_out/tasks.jsonl")}
    verdicts: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    hashes = {}
    for record in records:
        cell = record["cell"]
        assert expected[cell["run_id"]] == cell
        assert record["is_simulated"] is False
        events, torn = read_event_prefix(journal.event_path(cell["run_id"]))
        evaluation = None
        if record["artifact"]:
            artifact = BenchmarkRunArtifact.model_validate_json(json.dumps(record["artifact"]))
            evaluation = evaluate(
                artifact,
                truth[cell["task_id"]],
                docs,
                tasks[cell["task_id"]]["document_ids"],
                held_out=True,
            ).model_dump(mode="json")
        verdict = evaluation["verdict"] if evaluation else "FAIL"
        verdicts[verdict] += 1
        statuses[record["status"]] += 1
        rpath, epath = journal.result_path(cell["run_id"]), journal.event_path(cell["run_id"])
        score = {
            "cell": cell,
            "family_id": truth[cell["task_id"]].family_id,
            "raw_record_sha256": sha(rpath),
            "events_sha256": sha(epath),
            "record_status": record["status"],
            "terminal_reason": (record.get("artifact") or {}).get(
                "terminal_reason", record["status"]
            ),
            "verdict": verdict,
            "evaluation": evaluation,
            "torn_events": torn,
            "inference_started": sum(e["event"] == "inference_started" for e in events),
            "inference_finished": sum(e["event"] == "inference_finished" for e in events),
        }
        path = BASE / "scoring" / (cell["run_id"] + ".json")
        if path.exists():
            assert json.loads(path.read_text()) == score, "Previously scored evidence changed"
        elif persist_scores:
            save_new(path, score)
        hashes[cell["run_id"]] = {
            "record": sha(rpath),
            "events": sha(epath),
            "score": sha(path) if path.exists() else None,
        }
    return {
        "planned": len(plan),
        "completed": len(records),
        "remaining": len(plan) - len(records),
        "duplicates": 0,
        "verdicts": dict(verdicts),
        "record_statuses": dict(statuses),
        "frozen_manifest_sha256": sha(FROZEN / "freeze_manifest.json"),
        "per_run_hashes": hashes,
        "pending_are_not_finalized_missing": True,
        "started_without_final_record": sorted(
            p.stem for p in (OUTPUT / "events").glob("*.jsonl") if p.stem not in hashes
        ),
    }


def report(progress: dict[str, Any], *, reason: str, complete: bool) -> None:
    batch_paths = sorted((BASE / "batches").glob("batch_*.json"))
    batches = [json.loads(p.read_text()) for p in batch_paths]
    wall_s = sum(b["controller_wall_s"] for b in batches)
    storage = sum(p.stat().st_size for p in BASE.rglob("*") if p.is_file())
    scores = [json.loads(p.read_text()) for p in sorted((BASE / "scoring").glob("*.json"))]
    failures = [s for s in scores if s["verdict"] != "PASS"]
    failure_path = BASE / ("failure_ledger_" + identity(failures)[:16] + ".json")
    if not failure_path.exists():
        save_new(failure_path, failures)
    records = [json.loads(p.read_text()) for p in (OUTPUT / "records").glob("*.json")]
    measured_workflow_s = sum(r.get("measured_latency_ms") or 0 for r in records) / 1000
    text = f"""# Stage 6D held-out base benchmark

Status: {"COMPLETE" if complete else "PAUSED; NOT COMPLETE"}.
Updated UTC: {datetime.now(UTC).isoformat()}.
Experimental commit: {subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()}.
Annotated bench-v1 is fixed and must never be moved/recreated.

Planned base executions: {progress["planned"]}; finalized: {progress["completed"]};
remaining unstarted/pending: {progress["remaining"]}; duplicates: {progress["duplicates"]}.
Started without a final record: {json.dumps(progress["started_without_final_record"])}.
Independent v4 verdicts: {json.dumps(progress["verdicts"], sort_keys=True)}.
Infrastructure/final record statuses: {json.dumps(progress["record_statuses"], sort_keys=True)}.
Reason: {reason}. Pending cells are not finalized as missing.
Observed child-controller wall across preserved batch attempts: {wall_s:.3f} seconds.
Observed finalized workflow wall sum: {measured_workflow_s:.3f} seconds;
missing/interrupted wall is not imputed into this measured sum.
Current Stage 6D logical evidence storage: {storage} bytes (not allocated blocks).
Raw per-run wall, steps, tokens, costs, selections, validator reasons and resources
remain in base/records and base/events; post-hoc family/correctness/citation
records are in scoring. Batch resource/temperature samples and attempt logs are
preserved. Whole-host/GPU samples are not continuous per-process peaks.

The accepted 2,592 A-F base cells are byte-identical. The 6,480-cell full
blueprint includes 3,888 matched control/reference cells in separately balanced
panels, deferred to Stage 6E pending base review. The pre-execution amendment
adds necessary contemporaneous references; it does not pool panels.
no routing/generation/calibration/evaluator/ground-truth value was changed.
No unregistered significance testing or outcome-dependent retry occurred.
Genuine human annotations: zero; agreement undefined. UNRESOLVED remains strict zero.
Human semantic review is still required; no fabricated annotations are supplied.
Stage 6D evidence remains uncommitted. No controls were authorized by this worker.

Recovery: see STAGE_6D_HANDOVER.md. Do not rerun a STARTED uncertain cell.
"""
    if complete:
        analysis = json.loads((BASE / "independent_analysis.json").read_text())
        text += "\n## Frozen independent analysis\n\n"
        text += (
            "| Regime/strategy | N | Accuracy | Unresolved | Missing | Coverage | Risk | "
            "Mean analysis ms | Imputed N |\n"
        )
        text += "|---|---:|---:|---:|---:|---:|---:|---:|---:|\n"
        for key, cell in analysis["cells"].items():
            text += (
                f"| {key} | {cell['n']} | {cell['strict_accuracy']:.6f} | "
                f"{cell['unresolved']} | {cell['missing']} | {cell['answer_coverage']:.6f} | "
                f"{cell['selective_risk']} | {cell['latency_ms']['mean']:.3f} | "
                f"{cell['latency_ms']['imputed_n']} |\n"
            )
        text += "\nPreregistered P1-A E/F inference, with family dependence:\n\n```json\n"
        text += json.dumps(analysis["pairs"]["P1-A:E_minus_F"], indent=2) + "\n```\n"
        text += (
            "\nUsage, routing, predictions and matched-correct diagnostics: "
            "independent_analysis.json.\n"
        )
    text += f"\nFailure/interruption ledger: {failure_path.relative_to(ROOT).as_posix()}.\n"
    path = ROOT / "docs/STAGE_6D_REPORT.md"
    if path.exists():
        archive = BASE / "report_revisions" / (sha(path) + ".md")
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            shutil.copyfile(path, archive)
    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recover-interrupted", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    require_reviewed_tag()
    tagged = subprocess.check_output(["git", "show", "bench-v1:scripts/run_stage6d.py"])
    if tagged.replace(b"\r\n", b"\n") != Path(__file__).read_bytes().replace(b"\r\n", b"\n"):
        raise ValueError("Supervisor differs from reviewed tag")
    if args.status:
        print(
            json.dumps(
                {
                    k: v
                    for k, v in verify_and_score(persist_scores=False).items()
                    if k != "per_run_hashes"
                },
                indent=2,
            )
        )
        return
    BASE.mkdir(parents=True, exist_ok=True)
    lease = SQLiteCheckpointStore(BASE / "supervisor_lease.sqlite")
    with lease.claim_run("stage6d-base-supervisor"):
        plan_path = BASE / "base_execution_plan.jsonl"
        plan = base_plan(rows(FROZEN / "runs.jsonl"))
        if plan_path.exists():
            assert rows(plan_path) == plan
        else:
            with plan_path.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write("".join(json.dumps(c, sort_keys=True) + "\n" for c in plan))
        progress = verify_and_score()
        reason = "Completed all planned base cells"
        try:
            while progress["remaining"]:
                before = snapshot()
                append_event(BASE / "resource_samples.jsonl", before)
                if unsafe(before, cold=True):
                    raise RuntimeError("Cold resource/thermal/disk admission gate failed")
                index = (
                    max(
                        (int(p.name.split("_")[1]) for p in (BASE / "batches").glob("attempt_*")),
                        default=-1,
                    )
                    + 1
                )
                attempt_dir = BASE / "batches" / f"attempt_{index:04}"
                attempt_dir.mkdir(parents=True, exist_ok=False)
                cmd = [
                    sys.executable,
                    "-m",
                    "bench.runner.run_benchmark_v1",
                    "--execute-held-out",
                    "--base-only",
                    "--batch-size",
                    str(BASE_BATCH_SIZE),
                    "--output",
                    str(OUTPUT),
                ]
                if args.recover_interrupted:
                    cmd.append("--recover-interrupted")
                    args.recover_interrupted = False
                started = time.perf_counter()
                with (
                    (attempt_dir / "stdout.txt").open("x") as out,
                    (attempt_dir / "stderr.txt").open("x") as err,
                ):
                    child = subprocess.Popen(cmd, cwd=ROOT, stdout=out, stderr=err)
                    save_new(
                        attempt_dir / "launch.json",
                        {
                            "pid": child.pid,
                            "command": cmd,
                            "utc": datetime.now(UTC).isoformat(),
                        },
                    )
                    unsafe_stop = False
                    try:
                        while child.poll() is None:
                            try:
                                child.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                sample = snapshot()
                                append_event(BASE / "resource_samples.jsonl", sample)
                                if unsafe(sample, cold=False):
                                    unsafe_stop = True
                                    child.terminate()
                                    child.wait(timeout=15)
                    finally:
                        if child.poll() is None:
                            child.terminate()
                            child.wait(timeout=15)
                controller_wall_s = time.perf_counter() - started
                post_started = time.perf_counter()
                post_cleanup = cleanup()
                progress = verify_and_score()
                attempt = {
                    "index": index,
                    "command": cmd,
                    "returncode": child.returncode,
                    "controller_wall_s": controller_wall_s,
                    "postflight_scoring_wall_s": time.perf_counter() - post_started,
                    "unsafe_stop": unsafe_stop,
                    "preflight": before,
                    "postflight": snapshot(),
                    "cleanup": post_cleanup,
                    "progress": progress,
                }
                save_new(BASE / "batches" / f"batch_{index:04}.json", attempt)
                append_event(BASE / "progress.jsonl", progress)
                print(
                    json.dumps({k: v for k, v in progress.items() if k != "per_run_hashes"}),
                    flush=True,
                )
                if child.returncode or unsafe_stop or post_cleanup["after_resident"]:
                    raise RuntimeError("Batch paused: failure/unsafe state; no automatic retry")
            analysis_path = BASE / "independent_analysis.json"
            if not analysis_path.exists():
                subprocess.run(
                    [
                        sys.executable,
                        "scripts/recompute_benchmark_v1.py",
                        "--held-out",
                        "--base-only",
                        "--output",
                        str(OUTPUT),
                        "--write",
                        str(analysis_path),
                        "--export-review",
                        str(BASE / "blinded_review"),
                    ],
                    cwd=ROOT,
                    check=True,
                )
        except BaseException as exc:
            reason = f"{type(exc).__name__}: {exc}"
            append_event(BASE / "supervisor_events.jsonl", {"event": "paused", "reason": reason})
            try:
                cleanup()
            finally:
                progress = verify_and_score()
                report(progress, reason=reason, complete=False)
            raise
        report(progress, reason=reason, complete=True)
        paths = [
            p
            for p in BASE.rglob("*")
            if p.is_file()
            and ".sqlite" not in p.name
            and p.name not in ("SHA256SUMS.json", "BENCHMARK_SHA256SUMS.json")
            and not p.name.endswith(".run.lock")
        ]
        save_new(
            BASE / "BENCHMARK_SHA256SUMS.json",
            {"files": {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(paths)}},
        )


if __name__ == "__main__":
    main()
