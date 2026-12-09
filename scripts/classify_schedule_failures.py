"""Recount the rejected five-arm pool without importing its generator or auditor."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
AXES = (
    (),
    ("regime",),
    ("repeat",),
    ("regime", "repeat"),
    ("major_category",),
    ("major_category", "regime"),
    ("major_category", "repeat"),
    ("major_category", "regime", "repeat"),
    ("family_id",),
    ("family_id", "regime"),
    ("family_id", "repeat"),
    ("family_id", "regime", "repeat"),
)


def classify() -> dict[str, Any]:
    old = ROOT / "bench/results/stage6d1"
    plan = [
        json.loads(s)
        for s in (old / "rejected_control_full_candidate.jsonl").read_text().splitlines()
    ]
    meta = {r["task_id"]: r for r in json.loads((old / "allocation_metadata.json").read_text())}
    blocks: dict[tuple[str, str, int], list[str]] = defaultdict(list)
    for c in plan:
        if c["phase"] == "controls":
            blocks[c["task_id"], c["regime"], c["repeat"]].append(c["variant"])
    names = sorted(set(v for order in blocks.values() for v in order))
    groups: dict[str, list[list[str]]] = defaultdict(list)
    for (task, regime, repeat), order in blocks.items():
        labels = meta[task] | {"regime": regime, "repeat": repeat}
        for axes in AXES:
            key = "/".join(f"{k}={labels[k]}" for k in axes) if axes else "all"
            groups[key].append(order)
    result = []
    for key, orders in groups.items():
        b = len(orders)
        lo, hi = b // 5, (b + 4) // 5
        positions = Counter((v, i) for o in orders for i, v in enumerate(o))
        edges = Counter((a, z) for o in orders for a, z in zip(o, o[1:], strict=False))
        primary = "family_id=" not in key and "major_category=" not in key
        el, eh = (
            (42, 45) if primary and b == 216 else (28, 31) if primary and b == 144 else (lo, hi)
        )
        bad_pos = [
            (v, i, positions[v, i])
            for v in names
            for i in range(5)
            if not lo <= positions[v, i] <= hi
        ]
        bad_edge = [
            (a, z, edges[a, z])
            for a in names
            for z in names
            if a != z and not el <= edges[a, z] <= eh
        ]
        if not bad_pos and not (primary and bad_edge):
            continue
        affected = sorted({v for v, _, _ in bad_pos} | {a for a, _, _ in bad_edge})
        result.append(
            {
                "stratum": key,
                "panel": "rejected_five_unrelated_controls",
                "blocks": b,
                "strategies": names,
                "expected_position_range": [lo, hi],
                "observed_position": [[positions[v, i] for i in range(5)] for v in names],
                "historical_predecessor_gate_range": [el, eh],
                "observed_predecessor": [[edges[a, z] for z in names] for a in names],
                "bad_position_cells": bad_pos,
                "bad_predecessor_cells": bad_edge,
                "predecessor_was_gated": primary,
                "affected_variants": affected,
                "residency_conditioned": "regime=" in key,
                "repetition_conditioned": "repeat=" in key,
                "subjects_and_repetitions_missing": False,
                "uniform_position_mathematically_possible": b % 5 == 0,
                "uniform_predecessor_arithmetic_possible": b % 5 == 0,
                "nearest_position_individually_possible": True,
                "joint_nearest_feasibility": "joint feasibility needs a design proof",
                "classification": ["genuine construction position defect in rejected pool"]
                + (["genuine gated predecessor defect"] if primary and bad_edge else [])
                + ["wrong comparison panel; missing contemporaneous E/F references"],
            }
        )
    expected = json.loads((old / "final_full_schedule_audit_v2.json").read_text())["errors"]
    keys = {
        s.split("controls/", 1)[1].split(": position", 1)[0]
        for s in expected
        if s.startswith("controls/")
    }
    assert {r["stratum"] for r in result} == keys and len(result) == 297
    return {
        "failed_checks": len(result),
        "position_defective_checks": sum(bool(r["bad_position_cells"]) for r in result),
        "gated_predecessor_defective_checks": sum(
            r["predecessor_was_gated"] and bool(r["bad_predecessor_cells"]) for r in result
        ),
        "checks_with_regime": sum(r["residency_conditioned"] for r in result),
        "checks_with_repeat": sum(r["repetition_conditioned"] for r in result),
        "exact_uniform_impossible_checks": sum(
            not r["uniform_position_mathematically_possible"] for r in result
        ),
        "important_distinction": "All defects and the wrong comparison unit are preserved.",
        "checks": sorted(result, key=lambda r: r["stratum"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", type=Path)
    args = parser.parse_args()
    value = classify()
    target = args.write or ROOT / "bench/results/stage6d2/failure_classification.json"
    with target.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")
    print(json.dumps({k: v for k, v in value.items() if k != "checks"}))
