"""Bounded, declared live DEVELOPMENT readiness exercise; never activates held-out inputs."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from bench.protocol.execution import RecordingExecutor, resources  # noqa: E402
from bench.protocol.manifest import build_plan, config, identity, rows, sha, verify_freeze  # noqa: E402
from bench.runner.run_benchmark_v1 import run  # noqa: E402
from bench.runner.run_stage3c_live_eval import _unload_approved_models  # noqa: E402

from switchboard.config import build_p1a_single_residency_config  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
)

BASE = ROOT / "bench/results/stage6d0"
OUTPUT = BASE / "live_dev"
PLAN = BASE / "preflight_plan.jsonl"


def save(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")


def storage() -> int:
    return sum(p.stat().st_size for p in OUTPUT.rglob("*") if p.is_file())


def prepare() -> None:
    verify_freeze()
    w1, w2 = "dev_w1_att_02_chemistry_bench", "dev_w2_03_makerspace_3d"
    all_cells = build_plan([w1, w2], config(), split="dev")
    cases = [
        (w1, "B", "P1-A", 0),
        (w2, "B", "P1-B", 0),
        (w1, "D", "P1-A", 0),
        (w2, "D", "P1-B", 0),
        (w2, "E", "P1-A", 0),
        (w1, "E_noesc", "P1-B", 0),
        (w2, "F", "P1-B", 0),
        (w1, "B", "P1-A", 1),  # Declared fault, a distinct logical cell, not a retry.
        (w1, "E_minus_residency", "P1-B", 0),
        (w2, "E_minus_budget", "P1-A", 0),
        (w1, "E_keepalive0", "P1-A", 0),
        (w2, "F_keepalive0", "P1-B", 0),
        (w2, "A", "P1-A", 0),
        (w1, "C", "P1-B", 0),
    ]
    cells = [
        next(c for c in all_cells if (c["task_id"], c["variant"], c["regime"], c["repeat"]) == case)
        for case in cases
    ]
    BASE.mkdir(parents=True, exist_ok=True)
    with PLAN.open("x", encoding="utf-8", newline="\n") as stream:
        for cell in cells:
            stream.write(json.dumps(cell, sort_keys=True) + "\n")
    save(
        BASE / "preflight_acceptance.json",
        {
            "declared_utc": datetime.now(UTC).isoformat(),
            "source_commit": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], text=True
            ).strip(),
            "freeze_sha256": sha(ROOT / "bench/configs/bench_v1/freeze_manifest.json"),
            "plan_sha256": sha(PLAN),
            "config_sha256": identity(config()),
            "normal_cells": 13,
            "planned_interruption_cells": 1,
            "fault_run_id": cells[7]["run_id"],
            "fault": "exit 86 after first real inference_finished fsync, before checkpoint/result",
            "batch_size": 4,
            "maximum_batches": 8,
            "minimum_disk_free_bytes": 2 * 1024**3,
            "criteria": [
                "Only these two frozen development tasks; all eleven variants and both regimes",
                "No routing, calibration, generation, ground-truth or evaluator changes",
                "Pinned real server/model identities and native hardware guards",
                "13 normal durable final records plus one explicitly sealed real interruption",
                "No reexecution of a started cell, regardless of quality or failure",
                "Independent scoring and exact 14-cell plan accounting",
                "Duplicate invocation produces no new calls or changed per-run evidence",
                "Approved model cleanup leaves no resident approved models",
                "Sample RAM/VRAM/storage about once per second; disclose probe overhead",
                "No quality threshold: wrong answers and abstentions remain evidence",
            ],
        },
    )
    print(json.dumps({"prepared": len(cells), "held_out_inference": 0}))


def child(*, recover: bool) -> None:
    acceptance = json.loads((BASE / "preflight_acceptance.json").read_text())
    original = RecordingExecutor.execute

    def injected(self: RecordingExecutor, request: Any) -> Any:
        result = original(self, request)
        if request.request_id.startswith(acceptance["fault_run_id"] + ":"):
            os._exit(86)
        return result

    # Fault instrumentation only; normal execution still calls the frozen implementation.
    RecordingExecutor.execute = injected  # type: ignore[method-assign]
    result = run(OUTPUT, real_dev=True, dev_plan=PLAN, batch_size=4, recover=recover)
    print(json.dumps(result), flush=True)


def exercise() -> None:
    verify_freeze()
    acceptance = json.loads((BASE / "preflight_acceptance.json").read_text())
    if sha(PLAN) != acceptance["plan_sha256"]:
        raise ValueError("Declared preflight plan changed")
    if OUTPUT.exists():
        raise FileExistsError("Preserve every exercise attempt; do not rerun this driver")
    observations: list[dict[str, Any]] = []
    stop = threading.Event()

    def sample() -> None:
        while not stop.is_set():
            started = time.perf_counter()
            try:
                observations.append(
                    {
                        "utc": datetime.now(UTC).isoformat(),
                        "resources": resources(simulated=False),
                        "storage_bytes": storage(),
                        "disk_free_bytes": shutil.disk_usage(ROOT).free,
                        "probe_wall_ms": (time.perf_counter() - started) * 1000,
                    }
                )
            except Exception as exc:
                observations.append({"utc": datetime.now(UTC).isoformat(), "error": repr(exc)})
            stop.wait(1)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    started = time.perf_counter()
    history: list[dict[str, Any]] = []
    recover = False
    fault_seen = False
    try:
        for index in range(acceptance["maximum_batches"]):
            if shutil.disk_usage(ROOT).free < acceptance["minimum_disk_free_bytes"]:
                raise RuntimeError("Disk reserve breached: stop, preserve pending cells")
            cmd = [sys.executable, str(Path(__file__).resolve()), "--child"]
            if recover:
                cmd.append("--recover")
            tick, before = time.perf_counter(), storage()
            completed = subprocess.run(cmd, capture_output=True, text=True)
            attempt = {
                "index": index,
                "command": cmd,
                "exit_code": completed.returncode,
                "stdout": completed.stdout,
                "stderr": completed.stderr,
                "wall_ms": (time.perf_counter() - tick) * 1000,
                "storage_before_bytes": before,
                "storage_after_bytes": storage(),
                "durable_records": len(list((OUTPUT / "records").glob("*.json"))),
                "event_files": len(list((OUTPUT / "events").glob("*.jsonl"))),
            }
            save(BASE / f"batch_attempt_{index:02}.json", attempt)
            history.append(attempt)
            print(json.dumps(attempt), flush=True)
            if completed.returncode == 86:
                if fault_seen:
                    raise RuntimeError("Unexpected repeated fault")
                fault_seen, recover = True, True
            elif completed.returncode:
                raise RuntimeError("Unexpected batch failure preserved; no automatic retry")
            else:
                recover = False
                if attempt["durable_records"] == len(rows(PLAN)):
                    break
        else:
            raise RuntimeError("Declared batch bound exhausted")
        if not fault_seen:
            raise RuntimeError("Declared interruption was not exercised")
        prior = {
            str(p.relative_to(OUTPUT)): sha(p)
            for folder in ("records", "events")
            for p in (OUTPUT / folder).glob("*")
        }
        duplicate = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--child"],
            capture_output=True,
            text=True,
        )
        after = {name: sha(OUTPUT / name) for name in prior}
        save(
            BASE / "duplicate_check.json",
            {
                "exit_code": duplicate.returncode,
                "stdout": duplicate.stdout,
                "stderr": duplicate.stderr,
                "per_run_evidence_unchanged": prior == after,
                "before": prior,
                "after": after,
            },
        )
        if duplicate.returncode or prior != after:
            raise RuntimeError("Duplicate prevention failed")
    finally:
        cfg = build_p1a_single_residency_config()
        admin = OllamaHttpTransport(OllamaTransportConfig(base_url=cfg.ollama_base_url))
        try:
            save(
                BASE / "final_cleanup.json",
                _unload_approved_models(admin, (cfg.small_model.tag, cfg.large_model.tag)),
            )
        finally:
            admin.close()
        stop.set()
        sampler.join(timeout=10)
        save(BASE / "resource_samples.json", observations)
        save(
            BASE / "exercise_summary.json",
            {"wall_ms": (time.perf_counter() - started) * 1000, "attempts": history},
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--exercise", action="store_true")
    parser.add_argument("--child", action="store_true")
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    if args.prepare:
        prepare()
    elif args.child:
        child(recover=args.recover)
    elif args.exercise:
        exercise()
    else:
        parser.error("Choose --prepare or --exercise")


if __name__ == "__main__":
    main()
