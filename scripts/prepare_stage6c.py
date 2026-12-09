"""Create preregistration candidates, never run inference or create a Git tag."""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from bench.protocol.manifest import (  # noqa: E402
    DATASET,
    DATASET_SHA,
    FROZEN,
    build_plan,
    canonical,
    python_inventory,
    rows,
    sha,
)

from switchboard.config import VERIFIED_LARGE_MODEL, VERIFIED_SMALL_MODEL  # noqa: E402
from switchboard.resource_guard import ResourcePolicy  # noqa: E402
from switchboard.router import CostPolicy, RecoveryPolicyMode, stage0_p1_timings  # noqa: E402

DOCUMENTS = (
    "SCHEDULING_AMENDMENT.md",
    "PREREGISTRATION.md",
    "STATISTICAL_ANALYSIS_PLAN.md",
    "BENCHMARK_PROTOCOL.md",
    "BENCHMARK_REPRODUCE.md",
    "BLINDED_REVIEW_INSTRUCTIONS.md",
    "adr/0029-final-methodology-and-preregistration.md",
)


def write_new(path: Path, payload: Any) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def power_scenarios() -> dict[str, Any]:
    scenarios = []
    for q in (0.01, 0.05, 0.10, 0.25):
        for rho in (0.0, 0.25, 0.5, 1.0):
            effective_n = 72 / (1 + 2 * rho)
            se = math.sqrt(q / effective_n)
            z = 0.03 / se - 1.6448536269514722
            scenarios.append(
                {
                    "hypothetical_discordance_q": q,
                    "hypothetical_within_family_icc": rho,
                    "effective_n_approx": effective_n,
                    "se_pp_approx": 100 * se,
                    "normal_approx_power_at_zero_true_delta": 0.5
                    * (1 + math.erf(z / math.sqrt(2))),
                }
            )
    return {
        "status": "planning_scenarios_not_observed_success_probabilities",
        "zero_loss_one_sided_95_upper_independent_72": 1 - 0.05 ** (1 / 72),
        "zero_loss_one_sided_95_upper_independent_24_families": 1 - 0.05 ** (1 / 24),
        "minimum_independent_zero_loss_trials_to_bound_loss_below_3pct": math.ceil(
            math.log(0.05) / math.log(0.97)
        ),
        "scenarios": scenarios,
        "limitations": "Normal approximation ignores discreteness; no power guarantee",
    }


def initialize() -> None:
    FROZEN.mkdir(parents=True, exist_ok=True)
    calibration = ROOT / "bench/results/stage6b1/stage6b1_dev_calibration_20261207T211032Z.json"
    snapshot = FROZEN / "calibration.json"
    if snapshot.exists():
        raise FileExistsError("Candidate already initialized; do not overwrite calibration")
    shutil.copyfile(calibration, snapshot)
    variants: dict[str, Any] = {}
    for v in (
        "A",
        "B",
        "C",
        "D",
        "E",
        "F",
        "E_noesc",
        "E_minus_residency",
        "E_minus_budget",
        "E_keepalive0",
        "F_keepalive0",
    ):
        variants[v] = {
            "strategy": v
            if v in "ABCDEF"
            else ("F" if v.startswith("F_") else "E_noesc" if v == "E_noesc" else "E"),
            "keep_alive": 0 if "keepalive0" in v else "5m",
            "residency_blind": v == "E_minus_residency",
            "no_prediction_budget": v == "E_minus_budget",
        }
    policy = CostPolicy(
        recovery_mode=RecoveryPolicyMode.BETA_OR_LARGE_FALLBACK,
        beta_penalty_z=0.0,
        allow_within_ctx_prompt_fallback=True,
    )
    cfg = {
        "schema_version": "switchboard_bench_v1_candidate",
        "dataset_sha256": DATASET_SHA,
        "source_base_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "calibration_path": snapshot.relative_to(ROOT).as_posix(),
        "calibration_sha256": sha(snapshot),
        "original_calibration": calibration.relative_to(ROOT).as_posix(),
        "new_calibration_episodes": 0,
        "models": {
            "small": VERIFIED_SMALL_MODEL.model_dump(mode="json"),
            "large": VERIFIED_LARGE_MODEL.model_dump(mode="json"),
        },
        "routing_policy": policy.model_dump(mode="json"),
        "hardware": {
            "platform": "Windows",
            "python": "3.12.16",
            "ollama_version": "0.40.21",
            "gpu_identity": "NVIDIA GeForce RTX 4060 Laptop GPU, 617.71, 8188 MiB",
            "stage0_ollama_version": "0.40.19",
            "transfer_limitation": "No reprofile; rates/calibration transfer is uncertain",
        },
        "timing_calibrations": [t.model_dump(mode="json") for t in stage0_p1_timings()],
        "resource_policy": ResourcePolicy().model_dump(mode="json"),
        "evaluator": "stage6c_eval_v4",
        "variants": variants,
        "regimes": ["P1-A", "P1-B"],
        "timing_repeats": 3,
        "ordering_seed": 20261208,
        "model_seed": 42,
        "bootstrap_seed": 20261209,
        "bootstrap_resamples": 10000,
        "retrieval": {"kind": "deterministic_bm25", "top_k": 4},
        "generation": {
            "num_ctx": 2048,
            "num_predict": 192,
            "temperature": 0.0,
            "seed": 42,
            "response_format": "json",
            "timeout_s": 120.0,
            "num_gpu": None,
        },
        "context": {"generation_reserve": 256, "template_reserve": 64, "prompt_budget": 1728},
        "execution": {
            "max_total_latency_ms": 120000.0,
            "w1_max_steps": 5,
            "w2_max_steps": 4,
            "w1_max_attempts": 7,
            "w2_max_attempts": 6,
            "max_escalations": 2,
            "checkpoint": "SQLite WAL synchronous FULL",
            "initial_residency": "cold_empty",
        },
        "preflight": {"minimum_ram_bytes": 1536 * 1024 * 1024, "minimum_vram_mib": 4850},
        "matrix": {
            "base_cells": 864,
            "base_executions": 2592,
            "noesc": 432,
            "residency_ablation": 432,
            "budget_ablation": 432,
            "keepalive0": 864,
            "total_executions": 4752,
            "hardware_profiles": 1,
        },
        "break_even": {
            "mandatory_llm_steps": 2,
            "swap_rate_edges": [0, 0.25, 0.5, 0.75, 1.0],
            "beyond_last_edge": "1_or_more",
            "threshold_formula": "(T_F-T_E0)/(K*C_swap)",
        },
        "learned_router": "deferred, no trained artifact; H4 not tested",
        "hardware_P2": "deferred",
        "human_primary": "strict deterministic v4; UNRESOLVED=0; human sensitivity separate",
    }
    write_new(FROZEN / "experiment.json", cfg)
    # Opaque identifiers only; no held-out labels/content are used for decisions.
    plan = build_plan(
        [r["task_id"] for r in rows(DATASET / "held_out/tasks.jsonl")], cfg, split="held_out"
    )
    with (FROZEN / "runs.jsonl").open("x", encoding="utf-8", newline="\n") as fh:
        for cell in plan:
            fh.write(canonical(cell) + "\n")
    write_new(FROZEN / "power_scenarios.json", power_scenarios())
    write_new(
        FROZEN / "tag_candidate.json",
        {
            "tag": "bench-v1",
            "type": "annotated",
            "status": "NOT_CREATED_REVIEW_REQUIRED",
            "commit": "reviewed Stage 6C commit, not current base",
            "contents": [
                "docs/PREREGISTRATION.md",
                "docs/STATISTICAL_ANALYSIS_PLAN.md",
                "docs/BENCHMARK_PROTOCOL.md",
                "bench/configs/bench_v1/freeze_manifest.json",
            ],
            "preconditions": [
                "explicit human acceptance",
                "all gates pass",
                "commit Stage 6C separately",
                "clean frozen sources at tag",
                "held_out_inference_runs=0",
            ],
        },
    )
    print(f"Prepared {len(plan)} planned executions; no inference, no tag")


def freeze(*, refresh: bool) -> None:
    tagged = (
        subprocess.run(
            ["git", "rev-parse", "--verify", "refs/tags/bench-v1"], capture_output=True
        ).returncode
        == 0
    )
    if tagged:
        raise PermissionError("Never refresh a candidate after bench-v1 exists")
    path = FROZEN / "freeze_manifest.json"
    if path.exists() and not refresh:
        raise FileExistsError("Use explicit --refresh-review-freeze before acceptance only")
    names = [ROOT / "docs" / n for n in DOCUMENTS]
    names += [p for p in FROZEN.iterdir() if p.is_file() and p != path]
    names += [ROOT / n for n in python_inventory(ROOT)]
    names += [
        ROOT / p
        for p in (
            "bench/runner/run_benchmark_v1.py",
            "bench/runner/benchmark_adapter.py",
            "bench/runner/run_stage3c_live_eval.py",
            "scripts/prepare_stage6c.py",
            "scripts/recompute_benchmark_v1.py",
            "scripts/verify_stage6c.py",
            "scripts/audit_schedule.py",
            "scripts/classify_schedule_failures.py",
            "scripts/prove_panel_balance.py",
            "scripts/run_stage6d.py",
            "specs/Switchboard_v3_Build_Spec.pdf",
            "bench/datasets/v1.0.0/SHA256SUMS.json",
            "uv.lock",
            "pyproject.toml",
            ".python-version",
            ".gitattributes",
        )
    ]
    manifest: dict[str, Any] = {
        "schema_version": "bench_v1_review_freeze_sha256",
        "status": "CANDIDATE_NOT_ACCEPTED",
        "held_out_inference_runs": 0,
        "hash_rules": "raw bytes; Python source normalized to LF",
        "python_inventory": python_inventory(ROOT),
        "files": {
            p.relative_to(ROOT).as_posix(): {
                "canonical_lf": p.suffix == ".py",
                "sha256": sha(p, normalize_source=p.suffix == ".py"),
            }
            for p in sorted(set(names))
        },
    }
    if path.exists():
        revisions = ROOT / "bench/results/stage6c/freeze_revisions"
        revisions.mkdir(parents=True, exist_ok=True)
        prior = revisions / (sha(path) + ".json")
        if not prior.exists():
            shutil.copyfile(path, prior)
        path.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    else:
        write_new(path, manifest)
    print(f"Review freeze: {len(manifest['files'])} artifacts, sha256={sha(path)}; tag absent")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initialize", action="store_true")
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--refresh-review-freeze", action="store_true")
    parser.add_argument("--rebuild-review-plan", action="store_true")
    args = parser.parse_args()
    if args.initialize:
        initialize()
    if args.rebuild_review_plan:
        if (
            subprocess.run(
                ["git", "rev-parse", "--verify", "refs/tags/bench-v1"], capture_output=True
            ).returncode
            == 0
        ):
            raise PermissionError("Cannot rebuild an accepted/tagged plan")
        path = FROZEN / "runs.jsonl"
        archive = ROOT / "bench/results/stage6c/freeze_revisions"
        archive.mkdir(parents=True, exist_ok=True)
        prior = archive / ("runs_" + sha(path) + ".jsonl")
        if not prior.exists():
            shutil.copyfile(path, prior)
        cfg = json.loads((FROZEN / "experiment.json").read_text())
        plan = build_plan(
            [r["task_id"] for r in rows(DATASET / "held_out/tasks.jsonl")], cfg, split="held_out"
        )
        path.write_text("".join(canonical(c) + "\n" for c in plan), encoding="utf-8", newline="\n")
    if args.freeze or args.refresh_review_freeze:
        freeze(refresh=args.refresh_review_freeze)


if __name__ == "__main__":
    main()
