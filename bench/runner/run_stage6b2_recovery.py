"""One bounded dev-only Stage 6B.2 panel. Never overwrite or retry an experimental attempt."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bench.runner.benchmark_adapter import BenchmarkTaskAdapter
from bench.runner.run_stage3c_live_eval import _unload_approved_models
from bench.runner.run_stage6b1_recovery import PHASE5_MATCHED_DEV_TASKS, PHASE5_STRATEGIES

from switchboard.config import (
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.executors import OllamaExecutor
from switchboard.executors.ollama_transport import OllamaHttpTransport, OllamaTransportConfig
from switchboard.resource_guard import NvidiaSmiVramProvider, ResourceGuard, Win32HostRamProvider

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "bench/results/stage6b2"
CAL = ROOT / "bench/results/stage6b1/stage6b1_dev_calibration_20261207T211032Z.json"


def write_new(path: Path, payload: Any) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
        fh.write("\n")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    # A second invocation fails here, before contacting any model.
    write_new(
        OUT / "pre_experiment_criteria.json",
        {
            "created_utc": datetime.now(UTC).isoformat(),
            "base_commit": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip(),
            "tasks": list(PHASE5_MATCHED_DEV_TASKS),
            "strategies": list(PHASE5_STRATEGIES),
            "regimes": ["P1-A", "P1-B"],
            "planned_runs": 120,
            "repeats": 1,
            "calibration_sha256": hashlib.sha256(CAL.read_bytes()).hexdigest(),
            "dataset_manifest_sha256": hashlib.sha256(
                (ROOT / "bench/datasets/v1.0.0/SHA256SUMS.json").read_bytes()
            ).hexdigest(),
            "policy": {
                "mode": "beta_or_large_fallback",
                "beta_penalty_z": 0.0,
                "quality_threshold": 0.8,
                "allow_within_ctx_prompt_fallback": True,
            },
            "residency_protocol": "unload models before EVERY run; wall includes cold load",
            "evaluator_version": "stage6b2_eval_v3",
            "order": "P1-A then P1-B; task order fixed; rotate strategy order by task index",
            "acceptance": [
                "120 unique matched dev cells, no held-out inference and no paid APIs",
                "original evidence/dataset bytes unchanged; historical v1/v2 parity",
                "no support-related abstention inside declared structural fallback envelope",
                "out-of-support probabilities stay unknown; guards and validators unchanged",
                "report every attempt, failure, UNRESOLVED case and all requested metrics",
                "no requirement that adaptive strategies beat B or F",
            ],
            "limitations": [
                "exploratory dev reuse, not confirmatory or preregistered",
                "one timing repeat, eight family clusters, shared template ancestry",
                "causal future prompt approximation is not a guaranteed upper bound",
                "fallback beyond sample prompt max has no calibrated quality guarantee",
                "genuine dual-human review remains required",
            ],
            "source_sha256": {
                p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for folder in ("src", "bench/eval", "bench/runner")
                for p in sorted((ROOT / folder).rglob("*.py"))
            },
        },
    )
    adapter = BenchmarkTaskAdapter(
        dataset_root=ROOT / "bench/datasets/v1.0.0",
        calibration_path=CAL,
        split="dev",
        allow_within_ctx_prompt_fallback=True,
    )
    raw = OUT / "live_dev_runs.jsonl"
    resources: dict[str, Any] = {
        "before": {
            "ram": Win32HostRamProvider().read_ram().model_dump(mode="json"),
            "vram": NvidiaSmiVramProvider().read_vram().model_dump(mode="json"),
        }
    }
    guard = ResourceGuard.create_default()
    try:
        with raw.open("x", encoding="utf-8", newline="\n") as fh:
            for regime, cfg in (
                ("P1-A", build_p1a_single_residency_config()),
                ("P1-B", build_p1b_simultaneous_residency_config()),
            ):
                admin = OllamaHttpTransport(OllamaTransportConfig(base_url=cfg.ollama_base_url))
                executor = OllamaExecutor(config=cfg, resource_guard=guard)
                tags = (cfg.small_model.tag, cfg.large_model.tag)
                try:
                    for index, tid in enumerate(PHASE5_MATCHED_DEV_TASKS):
                        offset = index % len(PHASE5_STRATEGIES)
                        order = PHASE5_STRATEGIES[offset:] + PHASE5_STRATEGIES[:offset]
                        for strategy in order:
                            setup = _unload_approved_models(admin, tags)
                            artifact, trace = adapter.run_task(
                                task_id=tid,
                                strategy_variant=strategy,
                                config=cfg,
                                llm_executor=executor,
                                regime_label=regime,
                                run_tag="6b2final",
                            )
                            trace["cold_start_setup"] = setup
                            fh.write(json.dumps(trace, sort_keys=True) + "\n")
                            fh.flush()
                            os.fsync(fh.fileno())
                            print(
                                f"{regime} {strategy} {tid}: {artifact.terminal_outcome} "
                                f"{artifact.latency_ms}ms",
                                flush=True,
                            )
                finally:
                    executor.close()
                    resources[regime + "_cleanup"] = _unload_approved_models(admin, tags)
                    admin.close()
    except BaseException:
        write_new(
            OUT / "attempt_error.json",
            {"traceback": traceback.format_exc(), "created_utc": datetime.now(UTC).isoformat()},
        )
        raise
    finally:
        resources["after"] = {
            "ram": Win32HostRamProvider().read_ram().model_dump(mode="json"),
            "vram": NvidiaSmiVramProvider().read_vram().model_dump(mode="json"),
        }
        write_new(OUT / "resources.json", resources)


if __name__ == "__main__":
    main()
