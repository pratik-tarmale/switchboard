"""Stage 5B bounded offline & live Ollama fault-injection and crash-recovery evaluation."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.runner.run_stage3c_live_eval import _unload_approved_models  # noqa: E402

from switchboard.config import build_p1a_single_residency_config  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
)
from switchboard.planner import StepLifecycleState  # noqa: E402
from switchboard.resource_guard import NvidiaSmiVramProvider, Win32HostRamProvider  # noqa: E402
from switchboard.storage import SQLiteCheckpointStore  # noqa: E402

_CAL_PATH = _REPO_ROOT / "bench" / "results" / "stage4d_dev_calibration_20261207T090924Z.json"


def _cli_env() -> dict[str, str]:
    env = dict(os.environ)
    src_path = str(_REPO_ROOT / "src")
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{prev}" if prev else src_path
    return env


def _run_subprocess(args: list[str], *, timeout_s: float = 90.0) -> tuple[int, str, str, float]:
    from time import perf_counter

    t0 = perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "switchboard", *args],
        cwd=_REPO_ROOT,
        env=_cli_env(),
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    wall_ms = round((perf_counter() - t0) * 1000.0, 3)
    return proc.returncode, proc.stdout, proc.stderr, wall_ms


def _count_llm_calls(summary: dict[str, Any]) -> int:
    total = 0
    for rec in summary.get("steps", {}).values():
        if rec.get("executor_kind") == "llm":
            total += int(rec.get("attempt_count", 0))
    return total


def _committed_step_info(
    db_path: Path, run_id: str
) -> tuple[tuple[str, ...], int, int, float, str | None]:
    ckpt = SQLiteCheckpointStore(db_path).load_checkpoint(run_id)
    llm_calls_committed = sum(
        len(rec.attempts)
        for sid, rec in ckpt.state.step_states.items()
        if sid in ckpt.state.execution_order and rec.step_kind.value.startswith("llm_")
    )
    return (
        ckpt.state.execution_order,
        ckpt.total_attempts_used,
        llm_calls_committed,
        round(ckpt.prior_elapsed_ns / 1_000_000, 3),
        ckpt.cached_request_tier.value if ckpt.cached_request_tier else None,
    )


def _outputs_match_uninterrupted(base: dict[str, Any], candidate: dict[str, Any]) -> bool:
    if base.get("terminal_outcome") != candidate.get("terminal_outcome"):
        return False
    if base.get("workflow_kind") == "W1":
        return base.get("calculated_amount") == candidate.get("calculated_amount") and base.get(
            "draft_final_amount"
        ) == candidate.get("draft_final_amount")
    return base.get("verified_citations") == candidate.get("verified_citations")


def compute_stage5b_aggregates(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Independently recompute per-(mode, fault_category) Stage 5B recovery metrics from JSONL."""
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rec in records:
        grouped.setdefault((str(rec["exec_mode"]), str(rec["scenario_group"])), []).append(rec)

    out: dict[str, dict[str, Any]] = {}
    for (mode, group_name), group in sorted(grouped.items()):
        key = f"{mode}:{group_name}"
        out[key] = {
            "exec_mode": mode,
            "scenario_group": group_name,
            "runs": len(group),
            "recovered_count": sum(1 for r in group if r.get("recovery_success")),
            "failed_expected_count": sum(1 for r in group if r.get("terminal_outcome") == "FAILED"),
            "mean_wall_ms": round(sum(float(r["total_wall_ms"]) for r in group) / len(group), 3),
            "mean_recovery_wall_ms": round(
                sum(float(r.get("recovery_wall_ms", r["total_wall_ms"])) for r in group)
                / len(group),
                3,
            ),
            "repeated_steps_total": sum(int(r.get("repeated_steps", 0)) for r in group),
            "avoided_inference_calls_total": sum(
                int(r.get("avoided_inference_calls", 0)) for r in group
            ),
            "avoided_tokens_estimate_total": sum(
                int(r.get("avoided_tokens_estimate", 0)) for r in group
            ),
            "total_prompt_tokens": sum(int(r.get("total_prompt_eval_tokens", 0)) for r in group),
            "total_eval_tokens": sum(int(r.get("total_eval_tokens", 0)) for r in group),
            "output_matches_count": sum(1 for r in group if r.get("output_matches_uninterrupted")),
            "checkpoint_overhead_ms_values": [
                r["checkpoint_overhead_ms"]
                for r in group
                if r.get("checkpoint_overhead_ms") is not None
            ],
        }
    return out


def _run_suite_for_mode(
    *,
    exec_mode: str,
    mock: bool,
    run_ts: str,
    work_dir: Path,
    admin: OllamaHttpTransport | None = None,
    approved_tags: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    common_mock = ["--mock"] if mock else []
    mode_short = "off" if mock else "liv"
    tag_prefix = f"s5b-{mode_short}-{run_ts[-7:]}"

    cases: tuple[dict[str, Any], ...] = (
        {
            "case_id": "w1_strategy_e_beta",
            "short_id": "w1e",
            "workflow": "W1",
            "query": "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "strategy": "E",
            "extra_args": [
                "--calibration-json",
                str(_CAL_PATH),
                "--recovery-policy",
                "beta_or_large_fallback",
                "--beta-penalty-z",
                "0.0",
                "--expected-amount",
                "55.00",
            ],
            "kill_step": "extract_thresholds",
            "regime": "P1-B",
        },
        {
            "case_id": "w2_strategy_f_strict",
            "short_id": "w2f",
            "workflow": "W2",
            "query": (
                "How many general circulation volumes can undergraduate students borrow "
                "and for how many calendar days?"
            ),
            "strategy": "F",
            "extra_args": [
                "--calibration-json",
                str(_CAL_PATH),
                "--recovery-policy",
                "strict_or_large_fallback",
            ],
            "kill_step": "answer_with_citations",
            "regime": "P1-A",
        },
    )

    for case in cases:
        if admin is not None and approved_tags:
            _unload_approved_models(admin, approved_tags)
            time.sleep(1.5)
        base_args = [
            "run",
            "--workflow",
            case["workflow"],
            "--query",
            case["query"],
            "--strategy",
            case["strategy"],
            "--regime",
            case["regime"],
            "--top-k",
            "2",
            *case["extra_args"],
            *common_mock,
        ]
        if admin is not None:
            # Warm active tier(s) once before paired timing so with_ckpt vs no_ckpt measures
            # SQLite WAL fsync overhead without cold-load skew.
            _run_subprocess([*base_args, "--run-id", f"{tag_prefix}-{case['short_id']}-warm"])

        # 1. Uninterrupted without checkpointing.
        rc_nc, out_nc, err_nc, sub_nc_ms = _run_subprocess(
            [*base_args, "--run-id", f"{tag_prefix}-{case['short_id']}-nc"]
        )
        if rc_nc != 0:
            raise RuntimeError(f"Uninterrupted no-ckpt failed ({case['case_id']}): {err_nc}")
        sum_nc = json.loads(out_nc)
        nc_record: dict[str, Any] = {
            **sum_nc,
            "exec_mode": exec_mode,
            "case_id": case["case_id"],
            "scenario_group": "fault2_uninterrupted_no_ckpt",
            "recovery_success": sum_nc["terminal_outcome"] == "ANSWER",
            "recovery_wall_ms": sum_nc["total_wall_ms"],
            "subprocess_wall_ms": sub_nc_ms,
            "repeated_steps": 0,
            "avoided_inference_calls": 0,
            "avoided_tokens_estimate": 0,
            "output_matches_uninterrupted": True,
            "checkpoint_overhead_ms": None,
        }
        records.append(nc_record)

        # 2. Uninterrupted with SQLite checkpointing (measures overhead vs no-ckpt).
        ckpt_unint_db = work_dir / f"{case['case_id']}_unint.db"
        rc_wc, out_wc, err_wc, sub_wc_ms = _run_subprocess(
            [
                *base_args,
                "--run-id",
                f"{tag_prefix}-{case['short_id']}-wc",
                "--checkpoint-db",
                str(ckpt_unint_db),
            ]
        )
        if rc_wc != 0:
            raise RuntimeError(f"Uninterrupted with-ckpt failed ({case['case_id']}): {err_wc}")
        sum_wc = json.loads(out_wc)
        overhead_ms = round(float(sum_wc["total_wall_ms"]) - float(sum_nc["total_wall_ms"]), 3)
        records.append(
            {
                **sum_wc,
                "exec_mode": exec_mode,
                "case_id": case["case_id"],
                "scenario_group": "fault2_uninterrupted_with_ckpt",
                "recovery_success": sum_wc["terminal_outcome"] == "ANSWER",
                "recovery_wall_ms": sum_wc["total_wall_ms"],
                "subprocess_wall_ms": sub_wc_ms,
                "repeated_steps": 0,
                "avoided_inference_calls": 0,
                "avoided_tokens_estimate": 0,
                "output_matches_uninterrupted": _outputs_match_uninterrupted(sum_nc, sum_wc),
                "checkpoint_overhead_ms": overhead_ms,
            }
        )

        # 3. Fault 2: Actual CLI subprocess crash after committing kill_step, then --resume.
        kill_db = work_dir / f"{case['case_id']}_kill.db"
        kill_run_id = f"{tag_prefix}-{case['short_id']}-kr"
        rc_k1, _, err_k1, sub_k1_ms = _run_subprocess(
            [
                *base_args,
                "--run-id",
                kill_run_id,
                "--checkpoint-db",
                str(kill_db),
                "--fault-inject",
                "kill_after_commit",
                "--fault-step",
                str(case["kill_step"]),
            ]
        )
        if rc_k1 != 137:
            raise RuntimeError(
                f"Expected exit 137 from kill_after_commit ({case['case_id']}), "
                f"got {rc_k1}: {err_k1}"
            )
        pre_ckpt = SQLiteCheckpointStore(kill_db).load_checkpoint(kill_run_id)
        committed_order, committed_atts, committed_llm, pre_crash_ms, f_tier_committed = (
            _committed_step_info(kill_db, kill_run_id)
        )
        pre_succeeded_attempts = {
            sid: rec.attempts
            for sid, rec in pre_ckpt.state.step_states.items()
            if rec.state == StepLifecycleState.SUCCEEDED
        }

        # Verify retry-budget bypass rejected cleanly on resume attempt.
        rc_bypass, _, err_bypass, _ = _run_subprocess(
            [
                *base_args,
                "--run-id",
                kill_run_id,
                "--max-attempts",
                "18",
                "--checkpoint-db",
                str(kill_db),
                "--resume",
            ]
        )
        budget_bypass_blocked = rc_bypass != 0 and "conflicts with checkpoint" in err_bypass

        # Actual --resume recovery subprocess.
        rc_k2, out_k2, err_k2, sub_k2_ms = _run_subprocess(
            [
                *base_args,
                "--run-id",
                kill_run_id,
                "--checkpoint-db",
                str(kill_db),
                "--resume",
            ]
        )
        if rc_k2 != 0:
            raise RuntimeError(f"Checkpoint resume failed ({case['case_id']}): {err_k2}")
        sum_k2 = json.loads(out_k2)
        total_llm_wc = _count_llm_calls(sum_wc)
        reloaded_final = SQLiteCheckpointStore(kill_db).load_checkpoint(kill_run_id)
        committed_llm_set = set(committed_order)
        repeated_steps = sum(
            1
            for sid, pre_atts in pre_succeeded_attempts.items()
            if reloaded_final.state.step_states[sid].attempts != pre_atts
        )
        avoided_calls = (
            committed_llm if repeated_steps == 0 else max(0, committed_llm - repeated_steps)
        )
        # Estimate tokens saved vs restart-from-scratch from committed pre-crash steps:
        committed_step_tokens = sum(
            (att.inference_result.telemetry.prompt_eval_count or 0)
            + (att.inference_result.telemetry.eval_count or 0)
            for sid in committed_llm_set
            for att in reloaded_final.state.step_states[sid].attempts
            if att.inference_result is not None
        )
        preserved_f = case["strategy"] != "F" or (
            f_tier_committed is not None
            and sum_k2["model_tier"] == f_tier_committed
            and len(sum_k2["cost_selections"]) == 1
        )
        records.append(
            {
                **sum_k2,
                "exec_mode": exec_mode,
                "case_id": case["case_id"],
                "scenario_group": "fault2_checkpoint_resume",
                "recovery_success": (
                    sum_k2["terminal_outcome"] == "ANSWER"
                    and repeated_steps == 0
                    and preserved_f
                    and budget_bypass_blocked
                ),
                "recovery_wall_ms": sub_k2_ms,
                "pre_crash_committed_wall_ms": pre_crash_ms,
                "subprocess_crash_wall_ms": sub_k1_ms,
                "subprocess_resume_wall_ms": sub_k2_ms,
                "repeated_steps": repeated_steps,
                "avoided_inference_calls": avoided_calls,
                "avoided_tokens_estimate": committed_step_tokens if repeated_steps == 0 else 0,
                "output_matches_uninterrupted": _outputs_match_uninterrupted(sum_wc, sum_k2),
                "preserved_strategy_f_tier": preserved_f,
                "budget_bypass_blocked": budget_bypass_blocked,
                "committed_pre_crash_steps": list(committed_order),
                "committed_pre_crash_attempts": committed_atts,
                "uninterrupted_llm_calls": total_llm_wc,
                "checkpoint_overhead_ms": None,
            }
        )

        # 4. Restart-from-scratch baseline after crash (re-runs Steps 1..N fresh without resume).
        rc_rfs, out_rfs, err_rfs, sub_rfs_ms = _run_subprocess(
            [*base_args, "--run-id", f"{tag_prefix}-{case['short_id']}-rfs"]
        )
        if rc_rfs != 0:
            raise RuntimeError(f"Restart-from-scratch failed ({case['case_id']}): {err_rfs}")
        sum_rfs = json.loads(out_rfs)
        combined_scratch_wall_ms = round(float(pre_crash_ms) + float(sum_rfs["total_wall_ms"]), 3)
        records.append(
            {
                **sum_rfs,
                "exec_mode": exec_mode,
                "case_id": case["case_id"],
                "scenario_group": "fault2_restart_from_scratch",
                "total_wall_ms": combined_scratch_wall_ms,
                "recovery_wall_ms": sum_rfs["total_wall_ms"],
                "subprocess_wall_ms": sub_rfs_ms,
                "total_prompt_eval_tokens": int(sum_rfs["total_prompt_eval_tokens"])
                + sum(
                    att.inference_result.telemetry.prompt_eval_count or 0
                    for sid in committed_llm_set
                    for att in reloaded_final.state.step_states[sid].attempts
                    if att.inference_result is not None
                ),
                "total_eval_tokens": int(sum_rfs["total_eval_tokens"])
                + sum(
                    att.inference_result.telemetry.eval_count or 0
                    for sid in committed_llm_set
                    for att in reloaded_final.state.step_states[sid].attempts
                    if att.inference_result is not None
                ),
                "recovery_success": sum_rfs["terminal_outcome"] == "ANSWER",
                "repeated_steps": len(committed_order),
                "avoided_inference_calls": 0,
                "avoided_tokens_estimate": 0,
                "output_matches_uninterrupted": _outputs_match_uninterrupted(sum_wc, sum_rfs),
                "checkpoint_overhead_ms": None,
            }
        )

    # Fault 1: malformed_json at W1 extract_thresholds Attempt 1 under Strategy D.
    f1_db = work_dir / f"fault1_{exec_mode}.db"
    rc_f1, out_f1, err_f1, sub_f1_ms = _run_subprocess(
        [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "D",
            "--regime",
            "P1-B",
            "--top-k",
            "2",
            "--expected-amount",
            "55.00",
            "--run-id",
            f"{tag_prefix}-f1-d",
            "--checkpoint-db",
            str(f1_db),
            "--fault-inject",
            "malformed_json",
            "--fault-step",
            "extract_thresholds",
            "--fault-attempt",
            "1",
            *common_mock,
        ]
    )
    if rc_f1 != 0:
        raise RuntimeError(f"Fault 1 malformed_json run failed: {err_f1}")
    sum_f1 = json.loads(out_f1)
    f1_extract_attempts = int(sum_f1["steps"]["extract_thresholds"].get("attempt_count", 0))
    records.append(
        {
            **sum_f1,
            "exec_mode": exec_mode,
            "case_id": "w1_strategy_d_malformed_json",
            "scenario_group": "fault1_malformed_json_escalation",
            "recovery_success": (
                sum_f1["terminal_outcome"] == "ANSWER"
                and f1_extract_attempts == 2
                and 1 <= int(sum_f1["total_escalations"]) <= 2
            ),
            "recovery_wall_ms": sum_f1["total_wall_ms"],
            "subprocess_wall_ms": sub_f1_ms,
            "repeated_steps": 0,
            "avoided_inference_calls": 0,
            "avoided_tokens_estimate": 0,
            "output_matches_uninterrupted": sum_f1.get("calculated_amount") == "55.00"
            and sum_f1.get("draft_final_amount") == "55.00",
            "checkpoint_overhead_ms": None,
        }
    )

    # Fault 3a & 3b: model_unavailable & timeout -> FAILED without forbidden escalation.
    for fk, case_name, wf, q in (
        (
            "model_unavailable",
            "w2_strategy_d_model_unavailable",
            "W2",
            (
                "How many general circulation volumes can undergraduate students borrow "
                "and for how many calendar days?"
            ),
        ),
        (
            "timeout",
            "w1_strategy_d_timeout",
            "W1",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        ),
    ):
        f3_db = work_dir / f"fault3_{fk}_{exec_mode}.db"
        step_target = "answer_with_citations" if wf == "W2" else "extract_thresholds"
        rc_f3, out_f3, err_f3, sub_f3_ms = _run_subprocess(
            [
                "run",
                "--workflow",
                wf,
                "--query",
                q,
                "--strategy",
                "D",
                "--regime",
                "P1-B",
                "--top-k",
                "2",
                "--run-id",
                f"{tag_prefix}-f3-{fk[:6]}",
                "--checkpoint-db",
                str(f3_db),
                "--fault-inject",
                fk,
                "--fault-step",
                step_target,
                "--fault-attempt",
                "1",
                *common_mock,
            ]
        )
        if rc_f3 != 0:
            raise RuntimeError(f"Fault 3 ({fk}) run failed: {err_f3}")
        sum_f3 = json.loads(out_f3)
        records.append(
            {
                **sum_f3,
                "exec_mode": exec_mode,
                "case_id": case_name,
                "scenario_group": f"fault3_{fk}",
                "recovery_success": (
                    sum_f3["terminal_outcome"] == "FAILED" and sum_f3["total_escalations"] == 0
                ),
                "recovery_wall_ms": sum_f3["total_wall_ms"],
                "subprocess_wall_ms": sub_f3_ms,
                "repeated_steps": 0,
                "avoided_inference_calls": 0,
                "avoided_tokens_estimate": 0,
                "output_matches_uninterrupted": False,
                "checkpoint_overhead_ms": None,
            }
        )

    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stage 5B offline + live Ollama fault recovery suite."
    )
    parser.add_argument("--offline-only", action="store_true")
    args = parser.parse_args(argv)

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    offline_jsonl = results_dir / f"stage5b_offline_faults_{run_ts}.jsonl"
    live_jsonl = results_dir / f"stage5b_live_faults_{run_ts}.jsonl"
    summary_path = results_dir / f"stage5b_summary_{run_ts}.json"

    with tempfile.TemporaryDirectory(prefix="switchboard_s5b_") as tmp_str:
        work_dir = Path(tmp_str)
        offline_records = _run_suite_for_mode(
            exec_mode="offline_mock",
            mock=True,
            run_ts=run_ts,
            work_dir=work_dir / "offline",
        )
        offline_jsonl.write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in offline_records),
            encoding="utf-8",
        )
        print(f"Offline suite done: {len(offline_records)} records -> {offline_jsonl}", flush=True)

        live_records: list[dict[str, Any]] = []
        preflight: dict[str, Any] | None = None
        postflight: dict[str, Any] | None = None
        if not args.offline_only:
            p1a_cfg = build_p1a_single_residency_config()
            approved = (p1a_cfg.small_model.tag, p1a_cfg.large_model.tag)
            admin = OllamaHttpTransport(OllamaTransportConfig(base_url=p1a_cfg.ollama_base_url))
            try:
                init_clean = _unload_approved_models(admin, approved)
                preflight = {
                    "host_ram": Win32HostRamProvider().read_ram().model_dump(mode="json"),
                    "gpu_vram": NvidiaSmiVramProvider().read_vram().model_dump(mode="json"),
                    "initial_cleanup": init_clean,
                }
                live_records = _run_suite_for_mode(
                    exec_mode="live_ollama",
                    mock=False,
                    run_ts=run_ts,
                    work_dir=work_dir / "live",
                    admin=admin,
                    approved_tags=approved,
                )
                live_jsonl.write_text(
                    "".join(json.dumps(r, sort_keys=True) + "\n" for r in live_records),
                    encoding="utf-8",
                )
                final_clean = _unload_approved_models(admin, approved)
                postflight = {
                    "host_ram": Win32HostRamProvider().read_ram().model_dump(mode="json"),
                    "gpu_vram": NvidiaSmiVramProvider().read_vram().model_dump(mode="json"),
                    "final_cleanup": final_clean,
                }
            finally:
                admin.close()
            print(f"Live suite done: {len(live_records)} records -> {live_jsonl}", flush=True)

    all_recomputed_rows = [
        json.loads(line)
        for p in (offline_jsonl, *((live_jsonl,) if live_records else ()))
        for line in p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    aggregates = compute_stage5b_aggregates(all_recomputed_rows)
    payload = {
        "stage": "5B",
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "offline_jsonl": str(offline_jsonl.relative_to(_REPO_ROOT)).replace("\\", "/"),
        "live_jsonl": (
            str(live_jsonl.relative_to(_REPO_ROOT)).replace("\\", "/") if live_records else None
        ),
        "total_offline_records": len(offline_records),
        "total_live_records": len(live_records),
        "preflight": preflight,
        "postflight": postflight,
        "post_run_approved_residents": (
            postflight["final_cleanup"].get("after_approved_models", []) if postflight else None
        ),
        "aggregates": aggregates,
    }
    summary_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Summary written -> {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
