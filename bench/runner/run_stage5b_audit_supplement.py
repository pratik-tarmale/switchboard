"""Stage 5B research acceptance audit supplement: matched n=3 repeats & gap checks."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, stdev
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.runner.run_stage3c_live_eval import _unload_approved_models  # noqa: E402

from switchboard.config import (  # noqa: E402
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import RoutingStrategyId  # noqa: E402
from switchboard.executors import MockExecutor, OllamaExecutor  # noqa: E402
from switchboard.executors.calculator import parse_strict_decimal  # noqa: E402
from switchboard.executors.ollama_transport import (  # noqa: E402
    OllamaHttpTransport,
    OllamaTransportConfig,
)
from switchboard.planner import (  # noqa: E402
    StepLifecycleState,
    build_w1_workflow,
    build_w2_workflow,
)
from switchboard.resource_guard import NvidiaSmiVramProvider, Win32HostRamProvider  # noqa: E402
from switchboard.router import observe_approved_residency  # noqa: E402
from switchboard.storage import SQLiteCheckpointStore  # noqa: E402
from switchboard.validators.workflow_validators import extract_normalized_decimals  # noqa: E402

_CAL_PATH = _REPO_ROOT / "bench" / "results" / "stage4d_dev_calibration_20261207T090924Z.json"

# Two-sided t critical values at alpha=0.05 (df=1..10) for exploratory small-n intervals.
_T_CRIT_95: dict[int, float] = {
    1: 12.7062,
    2: 4.3027,
    3: 3.1824,
    4: 2.7764,
    5: 2.5706,
    6: 2.4469,
    7: 2.3646,
    8: 2.3060,
    9: 2.2622,
    10: 2.2281,
}


def wilson_ci_95(successes: int, total: int) -> dict[str, Any]:
    """Return exact Wilson 95% score interval for binary proportions."""
    if total <= 0:
        return {"k": 0, "n": 0, "rate": None, "ci_low": None, "ci_high": None}
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return {
        "k": successes,
        "n": total,
        "rate": round(p, 4),
        "ci_low": round(max(0.0, center - half), 4),
        "ci_high": round(min(1.0, center + half), 4),
    }


def continuous_summary(values: list[float]) -> dict[str, Any]:
    """Summarize numeric samples without overclaiming when n is small."""
    n = len(values)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "min": None, "max": None, "t_ci_95": None}
    m = round(mean(values), 3)
    if n == 1:
        v = round(values[0], 3)
        return {"n": 1, "mean": m, "sd": None, "min": v, "max": v, "t_ci_95": None}
    s = stdev(values)
    t_val = _T_CRIT_95.get(n - 1, 1.95996)
    half = t_val * (s / math.sqrt(n))
    return {
        "n": n,
        "mean": m,
        "sd": round(s, 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "t_ci_95": [round(m - half, 3), round(m + half, 3)],
    }


def check_ground_truth_correctness(workflow_kind: str, summary: dict[str, Any]) -> tuple[bool, str]:
    """Independently verify terminal output correctness against task ground truth."""
    if summary.get("terminal_outcome") != "ANSWER":
        return False, f"outcome={summary.get('terminal_outcome')}"
    if workflow_kind == "W1":
        calc = summary.get("calculated_amount")
        draft = summary.get("draft_final_amount")
        ok = calc == "55.00" and draft == "55.00"
        return ok, f"calc={calc}, draft={draft}, expected=55.00"
    ans = str(summary.get("answer") or "")
    sum_text = f"{summary.get('summary') or ''} {' '.join(summary.get('key_points') or [])}"
    ans_nums = extract_normalized_decimals(ans)
    sum_nums = extract_normalized_decimals(sum_text)
    expected_nums = {parse_strict_decimal("6").normalize(), parse_strict_decimal("14").normalize()}
    citations = summary.get("verified_citations") or []
    key_points = summary.get("key_points") or []
    ok = (
        expected_nums.issubset(ans_nums)
        and expected_nums.issubset(sum_nums)
        and len(citations) >= 1
        and len(key_points) >= 1
    )
    return ok, f"ans_nums={sorted(str(x) for x in ans_nums)}, cits={len(citations)}"


def _cli_env() -> dict[str, str]:
    env = dict(os.environ)
    src_path = str(_REPO_ROOT / "src")
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{prev}" if prev else src_path
    return env


def _run_subprocess(args: list[str], *, timeout_s: float = 90.0) -> tuple[int, str, str, float]:
    t0 = time.perf_counter_ns()
    proc = subprocess.run(
        [sys.executable, "-m", "switchboard", *args],
        cwd=_REPO_ROOT,
        env=_cli_env(),
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    wall_ms = round((time.perf_counter_ns() - t0) / 1_000_000, 3)
    return proc.returncode, proc.stdout, proc.stderr, wall_ms


def _count_llm_calls(summary: dict[str, Any]) -> int:
    return sum(
        int(rec.get("attempt_count", 0))
        for rec in summary.get("steps", {}).values()
        if rec.get("executor_kind") == "llm"
    )


def _measure_recovery_init(
    *,
    db_path: Path,
    run_id: str,
    workflow_kind: str,
    regime: str,
    strategy: str,
    mock: bool,
) -> dict[str, Any]:
    """Measure SQLite checkpoint load + SHA-256 verify + residency re-observation costs."""
    cfg = (
        build_p1b_simultaneous_residency_config()
        if regime == "P1-B"
        else build_p1a_single_residency_config()
    )
    wf = build_w1_workflow() if workflow_kind == "W1" else build_w2_workflow()
    store = SQLiteCheckpointStore(db_path)
    t_load0 = time.perf_counter_ns()
    ckpt = store.load_checkpoint(
        run_id,
        expected_workflow=wf,
        expected_config=cfg,
        expected_strategy=RoutingStrategyId(strategy),
    )
    sqlite_load_verify_ms = round((time.perf_counter_ns() - t_load0) / 1_000_000, 3)

    if mock:
        exec_obj: Any = MockExecutor()
    else:
        exec_obj = OllamaExecutor(config=cfg)
    try:
        t_obs0 = time.perf_counter_ns()
        tiers, observed, _ = observe_approved_residency(exec_obj, cfg)
        residency_reobserve_ms = round((time.perf_counter_ns() - t_obs0) / 1_000_000, 3)
    finally:
        if hasattr(exec_obj, "close"):
            exec_obj.close()
    return {
        "sqlite_load_verify_ms": sqlite_load_verify_ms,
        "residency_reobserve_ms": residency_reobserve_ms,
        "residency_observed": observed,
        "resident_tiers_before_resume": [t.value for t in (tiers or ())],
        "prior_elapsed_ms": round(ckpt.prior_elapsed_ns / 1_000_000, 3),
        "committed_order": list(ckpt.state.execution_order),
        "committed_attempts": ckpt.total_attempts_used,
    }


def _run_matched_fault2_matrix(
    *,
    exec_mode: str,
    mock: bool,
    run_ts: str,
    work_dir: Path,
    admin: OllamaHttpTransport | None,
    approved_tags: tuple[str, ...],
    repeats: int = 3,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    common_mock = ["--mock"] if mock else []
    mode_short = "off" if mock else "liv"
    tag_prefix = f"s5ba-{mode_short}-{run_ts[-7:]}"

    cases: tuple[dict[str, Any], ...] = (
        {
            "cell_id": "w1_strategy_e_beta_p1b",
            "short_id": "w1e",
            "workflow": "W1",
            "query": "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "strategy": "E",
            "regime": "P1-B",
            "kill_step": "extract_thresholds",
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
        },
        {
            "cell_id": "w2_strategy_f_strict_p1a",
            "short_id": "w2f",
            "workflow": "W2",
            "query": (
                "How many general circulation volumes can undergraduate students borrow "
                "and for how many calendar days?"
            ),
            "strategy": "F",
            "regime": "P1-A",
            "kill_step": "answer_with_citations",
            "extra_args": [
                "--calibration-json",
                str(_CAL_PATH),
                "--recovery-policy",
                "strict_or_large_fallback",
            ],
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
            _run_subprocess([*base_args, "--run-id", f"{tag_prefix}-{case['short_id']}-warm"])

        for rep in range(1, repeats + 1):
            # 1. Uninterrupted without checkpoint
            rc_nc, out_nc, err_nc, sub_nc_ms = _run_subprocess(
                [*base_args, "--run-id", f"{tag_prefix}-{case['short_id']}-r{rep}-nc"]
            )
            if rc_nc != 0:
                raise RuntimeError(f"no-ckpt failed ({case['cell_id']} r{rep}): {err_nc}")
            sum_nc = json.loads(out_nc)
            ok_nc, reason_nc = check_ground_truth_correctness(case["workflow"], sum_nc)
            records.append(
                {
                    **sum_nc,
                    "exec_mode": exec_mode,
                    "cell_id": case["cell_id"],
                    "scenario_group": "fault2_uninterrupted_no_ckpt",
                    "repeat_idx": rep,
                    "recovery_success": ok_nc,
                    "task_correct": ok_nc,
                    "correctness_detail": reason_nc,
                    "total_inproc_wall_ms": sum_nc["total_wall_ms"],
                    "post_resume_inproc_wall_ms": sum_nc["total_wall_ms"],
                    "total_two_subproc_wall_ms": sub_nc_ms,
                    "subprocess_wall_ms": sub_nc_ms,
                    "repeated_steps": 0,
                    "avoided_inference_calls": 0,
                    "avoided_tokens_estimate": 0,
                    "total_llm_calls": _count_llm_calls(sum_nc),
                    "checkpoint_overhead_inproc_ms": None,
                    "checkpoint_overhead_subproc_ms": None,
                }
            )

            # 2. Uninterrupted with SQLite WAL synchronous=FULL checkpointing
            wc_db = work_dir / f"{case['short_id']}_r{rep}_wc.db"
            rc_wc, out_wc, err_wc, sub_wc_ms = _run_subprocess(
                [
                    *base_args,
                    "--run-id",
                    f"{tag_prefix}-{case['short_id']}-r{rep}-wc",
                    "--checkpoint-db",
                    str(wc_db),
                ]
            )
            if rc_wc != 0:
                raise RuntimeError(f"with-ckpt failed ({case['cell_id']} r{rep}): {err_wc}")
            sum_wc = json.loads(out_wc)
            ok_wc, reason_wc = check_ground_truth_correctness(case["workflow"], sum_wc)
            records.append(
                {
                    **sum_wc,
                    "exec_mode": exec_mode,
                    "cell_id": case["cell_id"],
                    "scenario_group": "fault2_uninterrupted_with_ckpt",
                    "repeat_idx": rep,
                    "recovery_success": ok_wc,
                    "task_correct": ok_wc,
                    "correctness_detail": reason_wc,
                    "total_inproc_wall_ms": sum_wc["total_wall_ms"],
                    "post_resume_inproc_wall_ms": sum_wc["total_wall_ms"],
                    "total_two_subproc_wall_ms": sub_wc_ms,
                    "subprocess_wall_ms": sub_wc_ms,
                    "repeated_steps": 0,
                    "avoided_inference_calls": 0,
                    "avoided_tokens_estimate": 0,
                    "total_llm_calls": _count_llm_calls(sum_wc),
                    "checkpoint_overhead_inproc_ms": round(
                        float(sum_wc["total_wall_ms"]) - float(sum_nc["total_wall_ms"]), 3
                    ),
                    "checkpoint_overhead_subproc_ms": round(sub_wc_ms - sub_nc_ms, 3),
                }
            )

            # 3. Fault 2 subprocess os._exit(137) + isolated init timing + --resume
            kr_db = work_dir / f"{case['short_id']}_r{rep}_kr.db"
            kr_id = f"{tag_prefix}-{case['short_id']}-r{rep}-kr"
            rc_k1, _, err_k1, sub_k1_ms = _run_subprocess(
                [
                    *base_args,
                    "--run-id",
                    kr_id,
                    "--checkpoint-db",
                    str(kr_db),
                    "--fault-inject",
                    "kill_after_commit",
                    "--fault-step",
                    case["kill_step"],
                ]
            )
            if rc_k1 != 137:
                raise RuntimeError(f"Expected 137 crash ({case['cell_id']} r{rep}), got {rc_k1}")

            pre_ckpt = SQLiteCheckpointStore(kr_db).load_checkpoint(kr_id)
            pre_crash_inproc_ms = round(pre_ckpt.prior_elapsed_ns / 1_000_000, 3)
            committed_order = tuple(pre_ckpt.state.execution_order)
            pre_llm_calls = sum(
                len(rec.attempts)
                for sid, rec in pre_ckpt.state.step_states.items()
                if sid in committed_order and rec.step_kind.value.startswith("llm_")
            )
            pre_cold_loads = sum(
                1
                for sid in committed_order
                for att in pre_ckpt.state.step_states[sid].attempts
                if att.inference_result is not None
                and att.inference_result.residency_before.status.value == "not_resident"
                and att.inference_result.status.value == "succeeded"
            )
            pre_evictions = sum(
                len(att.inference_result.overhead.evicted_model_tags)
                for sid in committed_order
                for att in pre_ckpt.state.step_states[sid].attempts
                if att.inference_result is not None and att.inference_result.overhead is not None
            )
            pre_prompt_toks = sum(
                att.inference_result.telemetry.prompt_eval_count or 0
                for sid in committed_order
                for att in pre_ckpt.state.step_states[sid].attempts
                if att.inference_result is not None
            )
            pre_eval_toks = sum(
                att.inference_result.telemetry.eval_count or 0
                for sid in committed_order
                for att in pre_ckpt.state.step_states[sid].attempts
                if att.inference_result is not None
            )
            pre_succeeded_attempts = {
                sid: rec.attempts
                for sid, rec in pre_ckpt.state.step_states.items()
                if rec.state == StepLifecycleState.SUCCEEDED
            }
            init_probe = _measure_recovery_init(
                db_path=kr_db,
                run_id=kr_id,
                workflow_kind=case["workflow"],
                regime=case["regime"],
                strategy=case["strategy"],
                mock=mock,
            )

            rc_k2, out_k2, err_k2, sub_k2_ms = _run_subprocess(
                [*base_args, "--run-id", kr_id, "--checkpoint-db", str(kr_db), "--resume"]
            )
            if rc_k2 != 0:
                raise RuntimeError(f"Resume failed ({case['cell_id']} r{rep}): {err_k2}")
            sum_k2 = json.loads(out_k2)
            ok_k2, reason_k2 = check_ground_truth_correctness(case["workflow"], sum_k2)
            final_ckpt = SQLiteCheckpointStore(kr_db).load_checkpoint(kr_id)
            repeated_steps = sum(
                1
                for sid, pre_atts in pre_succeeded_attempts.items()
                if final_ckpt.state.step_states[sid].attempts != pre_atts
            )
            post_resume_inproc_ms = round(float(sum_k2["total_wall_ms"]) - pre_crash_inproc_ms, 3)
            preserved_f = case["strategy"] != "F" or (
                pre_ckpt.cached_request_tier is not None
                and sum_k2["model_tier"] == pre_ckpt.cached_request_tier.value
                and len(sum_k2["cost_selections"]) == 1
            )
            records.append(
                {
                    **sum_k2,
                    "exec_mode": exec_mode,
                    "cell_id": case["cell_id"],
                    "scenario_group": "fault2_checkpoint_resume",
                    "repeat_idx": rep,
                    "recovery_success": ok_k2 and repeated_steps == 0 and preserved_f,
                    "task_correct": ok_k2,
                    "correctness_detail": reason_k2,
                    "total_inproc_wall_ms": sum_k2["total_wall_ms"],
                    "post_resume_inproc_wall_ms": post_resume_inproc_ms,
                    "pre_crash_committed_wall_ms": pre_crash_inproc_ms,
                    "total_two_subproc_wall_ms": round(sub_k1_ms + sub_k2_ms, 3),
                    "subprocess_crash_wall_ms": sub_k1_ms,
                    "subprocess_resume_wall_ms": sub_k2_ms,
                    "cli_bootstrap_and_init_ms": round(sub_k2_ms - post_resume_inproc_ms, 3),
                    **init_probe,
                    "repeated_steps": repeated_steps,
                    "avoided_inference_calls": pre_llm_calls if repeated_steps == 0 else 0,
                    "avoided_tokens_estimate": (
                        (pre_prompt_toks + pre_eval_toks) if repeated_steps == 0 else 0
                    ),
                    "total_llm_calls": _count_llm_calls(sum_k2),
                    "preserved_strategy_f_tier": preserved_f,
                }
            )

            # 4. Matched restart-from-scratch baseline on BOTH denominators
            rc_rfs, out_rfs, err_rfs, sub_rfs_ms = _run_subprocess(
                [*base_args, "--run-id", f"{tag_prefix}-{case['short_id']}-r{rep}-rfs"]
            )
            if rc_rfs != 0:
                raise RuntimeError(f"Restart failed ({case['cell_id']} r{rep}): {err_rfs}")
            sum_rfs = json.loads(out_rfs)
            ok_rfs, reason_rfs = check_ground_truth_correctness(case["workflow"], sum_rfs)
            records.append(
                {
                    **sum_rfs,
                    "exec_mode": exec_mode,
                    "cell_id": case["cell_id"],
                    "scenario_group": "fault2_restart_from_scratch",
                    "repeat_idx": rep,
                    "recovery_success": ok_rfs,
                    "task_correct": ok_rfs,
                    "correctness_detail": reason_rfs,
                    "total_inproc_wall_ms": round(
                        pre_crash_inproc_ms + float(sum_rfs["total_wall_ms"]), 3
                    ),
                    "post_resume_inproc_wall_ms": sum_rfs["total_wall_ms"],
                    "pre_crash_committed_wall_ms": pre_crash_inproc_ms,
                    "total_two_subproc_wall_ms": round(sub_k1_ms + sub_rfs_ms, 3),
                    "subprocess_crash_wall_ms": sub_k1_ms,
                    "subprocess_resume_wall_ms": sub_rfs_ms,
                    "total_llm_calls": pre_llm_calls + _count_llm_calls(sum_rfs),
                    "total_prompt_eval_tokens": int(sum_rfs["total_prompt_eval_tokens"])
                    + pre_prompt_toks,
                    "total_eval_tokens": int(sum_rfs["total_eval_tokens"]) + pre_eval_toks,
                    "cold_load_count": int(sum_rfs["cold_load_count"]) + pre_cold_loads,
                    "eviction_count": int(sum_rfs["eviction_count"]) + pre_evictions,
                    "repeated_steps": len(committed_order),
                    "avoided_inference_calls": 0,
                    "avoided_tokens_estimate": 0,
                }
            )
    return records


def _run_edge_gap_scenarios(
    *,
    exec_mode: str,
    mock: bool,
    run_ts: str,
    work_dir: Path,
    admin: OllamaHttpTransport | None,
    approved_tags: tuple[str, ...],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    common_mock = ["--mock"] if mock else []
    mode_short = "off" if mock else "liv"
    tag_prefix = f"s5be-{mode_short}-{run_ts[-7:]}"

    # E1: Cold start P1-A W1 Strategy E -> crash after calculate_amount (SMALL hot) -> resume evicts
    # SMALL & cold-loads LARGE for draft_letter (n=2).
    for rep in (1, 2):
        if admin is not None and approved_tags:
            _unload_approved_models(admin, approved_tags)
            time.sleep(1.5)
        e1_db = work_dir / f"residency_shift_r{rep}.db"
        e1_id = f"{tag_prefix}-shift-r{rep}"
        w1_e_p1a_args = [
            "run",
            "--workflow",
            "W1",
            "--query",
            "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
            "--strategy",
            "E",
            "--regime",
            "P1-A",
            "--top-k",
            "2",
            "--calibration-json",
            str(_CAL_PATH),
            "--recovery-policy",
            "beta_or_large_fallback",
            "--beta-penalty-z",
            "0.0",
            "--expected-amount",
            "55.00",
            *common_mock,
        ]
        rc_s1, _, err_s1, sub_s1_ms = _run_subprocess(
            [
                *w1_e_p1a_args,
                "--run-id",
                e1_id,
                "--checkpoint-db",
                str(e1_db),
                "--fault-inject",
                "kill_after_commit",
                "--fault-step",
                "calculate_amount",
            ]
        )
        if rc_s1 != 137:
            raise RuntimeError(f"E1 crash failed (r{rep}): {err_s1}")
        pre_s1 = SQLiteCheckpointStore(e1_db).load_checkpoint(e1_id)
        pre_s1_ms = round(pre_s1.prior_elapsed_ns / 1_000_000, 3)
        init_s1 = _measure_recovery_init(
            db_path=e1_db,
            run_id=e1_id,
            workflow_kind="W1",
            regime="P1-A",
            strategy="E",
            mock=mock,
        )
        rc_s2, out_s2, err_s2, sub_s2_ms = _run_subprocess(
            [*w1_e_p1a_args, "--run-id", e1_id, "--checkpoint-db", str(e1_db), "--resume"]
        )
        if rc_s2 != 0:
            raise RuntimeError(f"E1 resume failed (r{rep}): {err_s2}")
        sum_s2 = json.loads(out_s2)
        ok_s2, reason_s2 = check_ground_truth_correctness("W1", sum_s2)
        post_s2_ms = round(float(sum_s2["total_wall_ms"]) - pre_s1_ms, 3)
        records.append(
            {
                **sum_s2,
                "exec_mode": exec_mode,
                "cell_id": "w1_strategy_e_p1a_residency_shift",
                "scenario_group": "fault2_p1a_cold_eviction_resume",
                "repeat_idx": rep,
                "recovery_success": ok_s2 and (int(sum_s2["cold_load_count"]) >= 1),
                "task_correct": ok_s2,
                "correctness_detail": reason_s2,
                "total_inproc_wall_ms": sum_s2["total_wall_ms"],
                "post_resume_inproc_wall_ms": post_s2_ms,
                "pre_crash_committed_wall_ms": pre_s1_ms,
                "total_two_subproc_wall_ms": round(sub_s1_ms + sub_s2_ms, 3),
                "subprocess_crash_wall_ms": sub_s1_ms,
                "subprocess_resume_wall_ms": sub_s2_ms,
                **init_s1,
                "repeated_steps": 0,
                "avoided_inference_calls": 1,
                "total_llm_calls": _count_llm_calls(sum_s2),
            }
        )

    # E2: Repeated 2-crash CLI recovery (crash 1 retrieve_policy -> crash 2 calculate -> resume 3)
    if admin is not None and approved_tags:
        _unload_approved_models(admin, approved_tags)
        time.sleep(1.0)
    e2_db = work_dir / "repeated_2crash.db"
    e2_id = f"{tag_prefix}-2crash"
    w1_e_p1b_args = [
        "run",
        "--workflow",
        "W1",
        "--query",
        "Calculate medical condonation makeup lab fee for 2 missed laboratories.",
        "--strategy",
        "E",
        "--regime",
        "P1-B",
        "--top-k",
        "2",
        "--calibration-json",
        str(_CAL_PATH),
        "--recovery-policy",
        "beta_or_large_fallback",
        "--beta-penalty-z",
        "0.0",
        "--expected-amount",
        "55.00",
        *common_mock,
    ]
    rc_e2_1, _, _, sub_e2_1 = _run_subprocess(
        [
            *w1_e_p1b_args,
            "--run-id",
            e2_id,
            "--checkpoint-db",
            str(e2_db),
            "--fault-inject",
            "kill_after_commit",
            "--fault-step",
            "retrieve_policy",
        ]
    )
    if rc_e2_1 != 137:
        raise RuntimeError(f"E2 crash1 expected 137, got {rc_e2_1}")
    ep1_ms = round(
        SQLiteCheckpointStore(e2_db).load_checkpoint(e2_id).prior_elapsed_ns / 1_000_000, 3
    )

    rc_e2_2, _, _, sub_e2_2 = _run_subprocess(
        [
            *w1_e_p1b_args,
            "--run-id",
            e2_id,
            "--checkpoint-db",
            str(e2_db),
            "--fault-inject",
            "kill_after_commit",
            "--fault-step",
            "calculate_amount",
            "--resume",
        ]
    )
    if rc_e2_2 != 137:
        raise RuntimeError(f"E2 crash2 expected 137, got {rc_e2_2}")
    ep2_ms = round(
        SQLiteCheckpointStore(e2_db).load_checkpoint(e2_id).prior_elapsed_ns / 1_000_000, 3
    )

    rc_e2_3, out_e2_3, err_e2_3, sub_e2_3 = _run_subprocess(
        [*w1_e_p1b_args, "--run-id", e2_id, "--checkpoint-db", str(e2_db), "--resume"]
    )
    if rc_e2_3 != 0:
        raise RuntimeError(f"E2 resume3 failed: {err_e2_3}")
    sum_e2_3 = json.loads(out_e2_3)
    ok_e2, reason_e2 = check_ground_truth_correctness("W1", sum_e2_3)
    records.append(
        {
            **sum_e2_3,
            "exec_mode": exec_mode,
            "cell_id": "w1_strategy_e_p1b_2crash",
            "scenario_group": "fault2_repeated_2crash_resume",
            "repeat_idx": 1,
            "recovery_success": ok_e2 and _count_llm_calls(sum_e2_3) == 2 and ep2_ms >= ep1_ms,
            "task_correct": ok_e2,
            "correctness_detail": reason_e2,
            "total_inproc_wall_ms": sum_e2_3["total_wall_ms"],
            "epoch1_inproc_wall_ms": ep1_ms,
            "epoch2_inproc_wall_ms": ep2_ms,
            "total_two_subproc_wall_ms": round(sub_e2_1 + sub_e2_2 + sub_e2_3, 3),
            "subprocess_resume_wall_ms": sub_e2_3,
            "repeated_steps": 0,
            "avoided_inference_calls": 1,
            "total_llm_calls": _count_llm_calls(sum_e2_3),
        }
    )

    # E3: Fault 1 under adaptive Strategy E (malformed_json on extract_thresholds attempt 1)
    for rep in (1, 2):
        f1e_db = work_dir / f"fault1_e_r{rep}.db"
        rc_f1e, out_f1e, err_f1e, sub_f1e_ms = _run_subprocess(
            [
                *w1_e_p1b_args,
                "--run-id",
                f"{tag_prefix}-f1e-r{rep}",
                "--checkpoint-db",
                str(f1e_db),
                "--fault-inject",
                "malformed_json",
                "--fault-step",
                "extract_thresholds",
                "--fault-attempt",
                "1",
            ]
        )
        if rc_f1e != 0:
            raise RuntimeError(f"E3 Fault1 Strategy E failed (r{rep}): {err_f1e}")
        sum_f1e = json.loads(out_f1e)
        ok_f1e, reason_f1e = check_ground_truth_correctness("W1", sum_f1e)
        ext_atts = int(sum_f1e["steps"]["extract_thresholds"].get("attempt_count", 0))
        records.append(
            {
                **sum_f1e,
                "exec_mode": exec_mode,
                "cell_id": "w1_strategy_e_malformed_json",
                "scenario_group": "fault1_strategy_e_escalation",
                "repeat_idx": rep,
                "recovery_success": ok_f1e and ext_atts == 2 and sum_f1e["total_escalations"] >= 1,
                "task_correct": ok_f1e,
                "correctness_detail": reason_f1e,
                "total_inproc_wall_ms": sum_f1e["total_wall_ms"],
                "total_two_subproc_wall_ms": sub_f1e_ms,
                "subprocess_wall_ms": sub_f1e_ms,
                "repeated_steps": 0,
                "avoided_inference_calls": 0,
                "total_llm_calls": _count_llm_calls(sum_f1e),
            }
        )

    # E4: Fault 3 under Strategy E (model_unavailable & timeout -> FAILED, 0 escalations)
    for fk in ("model_unavailable", "timeout"):
        f3e_db = work_dir / f"fault3_e_{fk}.db"
        rc_f3e, out_f3e, err_f3e, sub_f3e_ms = _run_subprocess(
            [
                *w1_e_p1b_args,
                "--run-id",
                f"{tag_prefix}-f3e-{fk[:6]}",
                "--checkpoint-db",
                str(f3e_db),
                "--fault-inject",
                fk,
                "--fault-step",
                "extract_thresholds",
                "--fault-attempt",
                "1",
            ]
        )
        if rc_f3e != 0:
            raise RuntimeError(f"E4 Fault3 Strategy E ({fk}) failed: {err_f3e}")
        sum_f3e = json.loads(out_f3e)
        records.append(
            {
                **sum_f3e,
                "exec_mode": exec_mode,
                "cell_id": f"w1_strategy_e_{fk}",
                "scenario_group": f"fault3_strategy_e_{fk}",
                "repeat_idx": 1,
                "recovery_success": (
                    sum_f3e["terminal_outcome"] == "FAILED"
                    and sum_f3e["total_escalations"] == 0
                    and sum_f3e["steps"]["retrieve_policy"]["state"] == "SUCCEEDED"
                ),
                "task_correct": False,
                "correctness_detail": sum_f3e["terminal_reason"],
                "total_inproc_wall_ms": sum_f3e["total_wall_ms"],
                "total_two_subproc_wall_ms": sub_f3e_ms,
                "subprocess_wall_ms": sub_f3e_ms,
                "repeated_steps": 0,
                "avoided_inference_calls": 0,
                "total_llm_calls": _count_llm_calls(sum_f3e),
            }
        )

    return records


def compute_audit_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Independently compute group metrics, matched paired diffs, and Wilson/t uncertainty."""
    by_group: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for r in rows:
        key = (str(r["exec_mode"]), str(r["cell_id"]), str(r["scenario_group"]))
        by_group.setdefault(key, []).append(r)

    groups: dict[str, dict[str, Any]] = {}
    for (mode, cell_id, group_name), grp in sorted(by_group.items()):
        n = len(grp)
        gkey = f"{mode}:{cell_id}:{group_name}"
        rec_k = sum(1 for r in grp if r.get("recovery_success"))
        ans_k = sum(1 for r in grp if r.get("terminal_outcome") == "ANSWER")
        cor_k = sum(1 for r in grp if r.get("task_correct"))
        dup_k = sum(1 for r in grp if int(r.get("repeated_steps", 0)) > 0)
        groups[gkey] = {
            "exec_mode": mode,
            "cell_id": cell_id,
            "scenario_group": group_name,
            "n": n,
            "answer_count": ans_k,
            "recovery_success_wilson_95": wilson_ci_95(rec_k, n),
            "task_correct_wilson_95": wilson_ci_95(cor_k, n),
            "duplicate_step_runs_wilson_95": wilson_ci_95(dup_k, n),
            "total_inproc_wall_ms": continuous_summary(
                [float(r["total_inproc_wall_ms"]) for r in grp]
            ),
            "post_resume_inproc_wall_ms": continuous_summary(
                [
                    float(r["post_resume_inproc_wall_ms"])
                    for r in grp
                    if r.get("post_resume_inproc_wall_ms") is not None
                ]
            ),
            "total_two_subproc_wall_ms": continuous_summary(
                [float(r["total_two_subproc_wall_ms"]) for r in grp]
            ),
            "sqlite_load_verify_ms": continuous_summary(
                [
                    float(r["sqlite_load_verify_ms"])
                    for r in grp
                    if r.get("sqlite_load_verify_ms") is not None
                ]
            ),
            "residency_reobserve_ms": continuous_summary(
                [
                    float(r["residency_reobserve_ms"])
                    for r in grp
                    if r.get("residency_reobserve_ms") is not None
                ]
            ),
            "cli_bootstrap_and_init_ms": continuous_summary(
                [
                    float(r["cli_bootstrap_and_init_ms"])
                    for r in grp
                    if r.get("cli_bootstrap_and_init_ms") is not None
                ]
            ),
            "repeated_steps_total": sum(int(r.get("repeated_steps", 0)) for r in grp),
            "avoided_inference_calls_total": sum(
                int(r.get("avoided_inference_calls", 0)) for r in grp
            ),
            "avoided_tokens_estimate_total": sum(
                int(r.get("avoided_tokens_estimate", 0)) for r in grp
            ),
            "total_llm_calls": sum(int(r.get("total_llm_calls", 0)) for r in grp),
            "total_prompt_tokens": sum(int(r.get("total_prompt_eval_tokens", 0)) for r in grp),
            "total_eval_tokens": sum(int(r.get("total_eval_tokens", 0)) for r in grp),
            "total_cold_loads": sum(int(r.get("cold_load_count", 0)) for r in grp),
            "total_evictions": sum(int(r.get("eviction_count", 0)) for r in grp),
            "total_eviction_ms": round(sum(float(r.get("total_eviction_ms", 0.0)) for r in grp), 3),
        }

    # Matched pairwise comparisons for n=3 cells
    paired: dict[str, dict[str, Any]] = {}
    cells = sorted({(str(r["exec_mode"]), str(r["cell_id"])) for r in rows})
    for mode, cell_id in cells:
        nc_map = {
            int(r["repeat_idx"]): r
            for r in rows
            if r["exec_mode"] == mode
            and r["cell_id"] == cell_id
            and r["scenario_group"] == "fault2_uninterrupted_no_ckpt"
        }
        wc_map = {
            int(r["repeat_idx"]): r
            for r in rows
            if r["exec_mode"] == mode
            and r["cell_id"] == cell_id
            and r["scenario_group"] == "fault2_uninterrupted_with_ckpt"
        }
        kr_map = {
            int(r["repeat_idx"]): r
            for r in rows
            if r["exec_mode"] == mode
            and r["cell_id"] == cell_id
            and r["scenario_group"] == "fault2_checkpoint_resume"
        }
        rfs_map = {
            int(r["repeat_idx"]): r
            for r in rows
            if r["exec_mode"] == mode
            and r["cell_id"] == cell_id
            and r["scenario_group"] == "fault2_restart_from_scratch"
        }
        if not (nc_map and wc_map and kr_map and rfs_map):
            continue
        reps = sorted(set(nc_map) & set(wc_map) & set(kr_map) & set(rfs_map))
        ckpt_inproc = [
            round(
                float(wc_map[i]["total_inproc_wall_ms"]) - float(nc_map[i]["total_inproc_wall_ms"]),
                3,
            )
            for i in reps
        ]
        ckpt_subproc = [
            round(
                float(wc_map[i]["total_two_subproc_wall_ms"])
                - float(nc_map[i]["total_two_subproc_wall_ms"]),
                3,
            )
            for i in reps
        ]
        res_vs_rfs_inproc = [
            round(
                float(kr_map[i]["total_inproc_wall_ms"])
                - float(rfs_map[i]["total_inproc_wall_ms"]),
                3,
            )
            for i in reps
        ]
        res_vs_rfs_two_sub = [
            round(
                float(kr_map[i]["total_two_subproc_wall_ms"])
                - float(rfs_map[i]["total_two_subproc_wall_ms"]),
                3,
            )
            for i in reps
        ]
        mean_rfs_in = mean(float(rfs_map[i]["total_inproc_wall_ms"]) for i in reps)
        mean_rfs_sub = mean(float(rfs_map[i]["total_two_subproc_wall_ms"]) for i in reps)
        paired[f"{mode}:{cell_id}"] = {
            "n_pairs": len(reps),
            "checkpoint_overhead_inproc_ms": {
                "diffs": ckpt_inproc,
                **continuous_summary(ckpt_inproc),
            },
            "checkpoint_overhead_subproc_ms": {
                "diffs": ckpt_subproc,
                **continuous_summary(ckpt_subproc),
            },
            "resume_minus_restart_inproc_ms": {
                "diffs": res_vs_rfs_inproc,
                "pct_change": round(100.0 * mean(res_vs_rfs_inproc) / mean_rfs_in, 2),
                **continuous_summary(res_vs_rfs_inproc),
            },
            "resume_minus_restart_two_subproc_ms": {
                "diffs": res_vs_rfs_two_sub,
                "pct_change": round(100.0 * mean(res_vs_rfs_two_sub) / mean_rfs_sub, 2),
                **continuous_summary(res_vs_rfs_two_sub),
            },
        }
    return {"groups": groups, "paired_comparisons": paired}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Stage 5B acceptance audit supplement.")
    parser.add_argument("--offline-only", action="store_true")
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)

    run_ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    results_dir = _REPO_ROOT / "bench" / "results"
    offline_jsonl = results_dir / f"stage5b_audit_offline_{run_ts}.jsonl"
    live_jsonl = results_dir / f"stage5b_audit_live_{run_ts}.jsonl"
    summary_path = results_dir / f"stage5b_audit_summary_{run_ts}.json"

    with tempfile.TemporaryDirectory(prefix="switchboard_s5b_audit_") as tmp_str:
        work_dir = Path(tmp_str)
        offline_rows = _run_matched_fault2_matrix(
            exec_mode="offline_mock",
            mock=True,
            run_ts=run_ts,
            work_dir=work_dir / "off_m",
            admin=None,
            approved_tags=(),
            repeats=args.repeats,
        ) + _run_edge_gap_scenarios(
            exec_mode="offline_mock",
            mock=True,
            run_ts=run_ts,
            work_dir=work_dir / "off_e",
            admin=None,
            approved_tags=(),
        )
        offline_jsonl.write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in offline_rows),
            encoding="utf-8",
        )
        print(f"Audit offline done: {len(offline_rows)} -> {offline_jsonl}", flush=True)

        live_rows: list[dict[str, Any]] = []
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
                live_rows = _run_matched_fault2_matrix(
                    exec_mode="live_ollama",
                    mock=False,
                    run_ts=run_ts,
                    work_dir=work_dir / "liv_m",
                    admin=admin,
                    approved_tags=approved,
                    repeats=args.repeats,
                ) + _run_edge_gap_scenarios(
                    exec_mode="live_ollama",
                    mock=False,
                    run_ts=run_ts,
                    work_dir=work_dir / "liv_e",
                    admin=admin,
                    approved_tags=approved,
                )
                live_jsonl.write_text(
                    "".join(json.dumps(r, sort_keys=True) + "\n" for r in live_rows),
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
            print(f"Audit live done: {len(live_rows)} -> {live_jsonl}", flush=True)

    recomp_rows = [
        json.loads(line)
        for p in (offline_jsonl, *((live_jsonl,) if live_rows else ()))
        for line in p.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    payload = {
        "stage": "5B-audit-supplement",
        "created_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repeats_per_fault2_cell": args.repeats,
        "offline_jsonl": str(offline_jsonl.relative_to(_REPO_ROOT)).replace("\\", "/"),
        "live_jsonl": (
            str(live_jsonl.relative_to(_REPO_ROOT)).replace("\\", "/") if live_rows else None
        ),
        "total_offline_records": len(offline_rows),
        "total_live_records": len(live_rows),
        "preflight": preflight,
        "postflight": postflight,
        "post_run_approved_residents": (
            postflight["final_cleanup"].get("after_approved_models", []) if postflight else None
        ),
        **compute_audit_summary(recomp_rows),
    }
    summary_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Audit summary written -> {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
