"""Frozen benchmark entry point. Defaults to planning; live held-out requires reviewed bench-v1."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from bench.protocol.execution import execute_cell, inputs, resources
from bench.protocol.journal import Journal, append_event
from bench.protocol.manifest import (
    DATASET,
    FROZEN,
    base_plan,
    build_plan,
    cell_run_id,
    config,
    identity,
    require_reviewed_tag,
    rows,
    verify_freeze,
)

from switchboard.storage.sqlite import SQLiteCheckpointStore


def run(
    output: Path,
    *,
    live: bool = False,
    recover: bool = False,
    limit: int | None = None,
    dev_tasks: int = 2,
    batch_size: int | None = None,
    real_dev: bool = False,
    dev_plan: Path | None = None,
    base_only: bool = False,
    controls_after_review: bool = False,
) -> dict[str, int]:
    if output.resolve().is_relative_to(DATASET.resolve()):
        raise ValueError("Never write results into the frozen dataset")
    if batch_size is not None and batch_size < 1:
        raise ValueError("Batch size must be positive")
    if base_only and controls_after_review:
        raise ValueError("Base and controls must use separate execution namespaces")
    if live and (real_dev or dev_plan is not None):
        raise ValueError("A development plan cannot alter the held-out matrix")
    if real_dev and dev_plan is None:
        raise ValueError("Live development requires an explicitly declared preflight plan")
    if live:
        require_reviewed_tag()  # Before input activation, output mutation or network tools.
        if base_only == controls_after_review:
            raise PermissionError(
                "Select base-only, or controls-after-review with separate authorization"
            )
        if limit is not None:
            raise ValueError(
                "Confirmatory execution may pause, but not select a favorable run subset"
            )
    else:
        verify_freeze()
    cfg = config()
    tasks, documents = inputs("held_out" if live else "dev")
    leaders = [next(t.task_id for t in tasks.values() if t.workflow == w) for w in ("W1", "W2")]
    dev_ids = (leaders + [t for t in sorted(tasks) if t not in leaders])[:dev_tasks]
    selected = rows(FROZEN / "runs.jsonl") if live else build_plan(dev_ids, cfg, split="dev")
    if dev_plan is not None:
        selected = rows(dev_plan)
        if len({c["run_id"] for c in selected}) != len(selected):
            raise ValueError("Development preflight plan contains duplicate identities")
        for c in selected:
            if (
                c["split"] != "dev"
                or c["task_id"] not in tasks
                or c["config_sha256"] != identity(cfg)
                or c["variant"] not in cfg["variants"]
                or c["regime"] not in cfg["regimes"]
                or c["repeat"] not in range(cfg["timing_repeats"])
            ):
                raise ValueError("Invalid development-only preflight plan")
            if c["run_id"] != cell_run_id(c):
                raise ValueError("Development run identity does not match frozen settings")
    if base_only:
        selected = base_plan(selected)
    elif controls_after_review:
        selected = [c for c in selected if c.get("phase") == "controls"]
    if limit is not None:
        selected = selected[:limit]
    namespace = {"config": cfg, "live": live}
    if controls_after_review:
        namespace["controls_after_review"] = True
    journal = Journal(output, identity(namespace))
    lease = SQLiteCheckpointStore(output / "batch_lease.sqlite")
    completed = skipped = 0
    with lease.claim_run("benchmark-v1-batch"):
        if recover:
            journal.recover_interrupted()
        if base_only and any(r["cell"].get("phase", "base") != "base" for r in journal.verify()):
            raise ValueError("Base-only namespace contains deferred control evidence")
        if any(
            r.get("is_simulated") is not None and r["is_simulated"] != (not (live or real_dev))
            for r in journal.verify()
        ):
            raise ValueError("Output namespace cannot mix simulated and genuine inference")
        append_event(
            output / "batch_events.jsonl",
            {
                "event": "batch_preflight",
                "controls_after_review": controls_after_review,
                "selection_scope": "controls_only"
                if controls_after_review
                else "base_only"
                if base_only
                else "full_matrix",
                "resources": resources(simulated=not (live or real_dev)),
                "is_simulated": not (live or real_dev),
            },
        )
        try:
            for cell in selected:
                if execute_cell(
                    cell, cfg, journal, tasks, documents, simulated=not (live or real_dev)
                ):
                    completed += 1
                else:
                    skipped += 1
                if batch_size is not None and completed >= batch_size:
                    append_event(
                        output / "batch_events.jsonl",
                        {"event": "safe_batch_boundary", "newly_completed": completed},
                    )
                    break
        except BaseException as exc:
            append_event(
                output / "batch_events.jsonl",
                {"event": "batch_paused", "reason": type(exc).__name__, "detail": str(exc)},
            )
            raise
        finally:
            append_event(
                output / "batch_events.jsonl",
                {
                    "event": "batch_postflight",
                    "resources": resources(simulated=not (live or real_dev)),
                    "is_simulated": not (live or real_dev),
                },
            )
    return {"new": completed, "already_complete": skipped, "verified": len(journal.verify())}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-held-out", action="store_true")
    parser.add_argument("--mock-dev", action="store_true")
    parser.add_argument("--live-dev", action="store_true")
    parser.add_argument("--dev-plan", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--recover-interrupted", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--batch-size", type=int)
    parser.add_argument("--base-only", action="store_true")
    parser.add_argument("--controls-after-review", action="store_true")
    args = parser.parse_args()
    if not args.execute_held_out and not args.mock_dev and not args.live_dev:
        verify_freeze()
        print(
            json.dumps(
                {
                    "base_cells": 864,
                    "base_executions": 2592,
                    "all_executions": 6480,
                    "held_out_inference": 0,
                }
            )
        )
        return
    if sum((args.mock_dev, args.live_dev, args.execute_held_out)) != 1:
        raise ValueError("Choose dev simulation or explicitly gated held-out execution")
    if args.output is None or (args.limit is not None and args.limit < 1):
        raise ValueError("Output required; limit must be positive")
    if args.output.resolve().is_relative_to(DATASET.resolve()):
        raise ValueError("Never write results into the frozen dataset")
    print(
        json.dumps(
            run(
                args.output,
                live=args.execute_held_out,
                recover=args.recover_interrupted,
                limit=args.limit,
                batch_size=args.batch_size,
                real_dev=args.live_dev,
                dev_plan=args.dev_plan,
                base_only=args.base_only,
                controls_after_review=args.controls_after_review,
            )
        )
    )


if __name__ == "__main__":
    main()
