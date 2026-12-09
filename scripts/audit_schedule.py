"""Independent comparison-panel audit; never imports a schedule generator."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BASE = tuple("ABCDEF")
PANELS = {
    "base": BASE,
    "no_escalation": ("F", "E_noesc"),
    "ablations": ("E", "E_minus_residency", "E_minus_budget"),
    "retention": ("E", "F", "E_keepalive0", "F_keepalive0"),
}
REGISTERED = {
    "no_escalation": {("E_noesc", "F")},
    "ablations": {("E", "E_minus_residency"), ("E", "E_minus_budget")},
    "retention": {
        ("E", "F"),
        ("E_keepalive0", "F_keepalive0"),
        ("E_keepalive0", "E"),
        ("F_keepalive0", "F"),
    },
}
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
PHYSICAL = {
    6: {"all": (84, 85, 11, 11), "regime": (42, 43, 5, 6), "stratum": (14, 14, 1, 2)},
    2: {"all": (326, 327, 105, 105), "regime": (162, 163, 52, 53), "stratum": (54, 54, 17, 18)},
    3: {"all": (192, 193, 46, 46), "regime": (96, 97, 23, 23), "stratum": (32, 32, 7, 8)},
    4: {"all": (134, 135, 28, 29), "regime": (67, 68, 14, 15), "stratum": (22, 23, 4, 5)},
}


def digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    return hashlib.sha256(raw).hexdigest()


def audit(
    plan: list[dict[str, Any]],
    cfg: dict[str, Any],
    metadata: list[dict[str, Any]],
    *,
    phase: str = "full",
) -> dict[str, Any]:
    meta = {r["task_id"]: r for r in metadata if r["split"] == "held_out"}
    chosen = (
        list(PANELS) if phase == "full" else list(PANELS)[1:] if phase == "controls" else [phase]
    )
    expected = set()
    for panel in chosen:
        for t, v, g, r in itertools.product(
            meta, PANELS[panel], cfg["regimes"], range(cfg["timing_repeats"])
        ):
            core = dict(
                task_id=t,
                variant=v,
                regime=g,
                repeat=r,
                split="held_out",
                config_sha256=digest(cfg),
            )
            if panel != "base" and v in BASE:
                core["reference_panel"] = panel
            expected.add("bv1_" + digest(core)[:48])
    actual = Counter(c["run_id"] for c in plan)
    errors = []
    definition = json.loads((ROOT / "bench/configs/bench_v1/schedule_allocation.json").read_text())
    declared = {p["panel_id"]: p for p in definition["panels"]}
    for panel, contrasts in REGISTERED.items():
        d = declared.get(panel, {})
        if (
            set(d.get("strategies", [])) != set(PANELS[panel])
            or {tuple(c) for c in d.get("comparisons", [])} != contrasts
            or set(d.get("references", [])) != set(PANELS[panel]) & set(BASE)
        ):
            errors.append(f"{panel}: registered comparison/reference definition changed")
    if set(actual) != expected or any(v != 1 for v in actual.values()):
        errors.append("Missing, duplicated or unexpected experimental identity")
    first_sequence = sum(
        432 * len(v)
        for k, v in PANELS.items()
        if list(PANELS).index(k) < list(PANELS).index(chosen[0])
    )
    blocks: dict[tuple[str, str, str, int], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    panel_order = []
    for i, c in enumerate(plan):
        panel = "base" if c.get("phase", "base") == "base" else c.get("panel_id", "rejected_pool")
        if panel not in chosen:
            errors.append("Unregistered control pool/panel or missing contemporaneous references")
            continue
        panel_order.append(list(PANELS).index(panel))
        if c["sequence"] != first_sequence + i:
            errors.append("Non-contiguous global sequence")
        core = {
            k: c[k] for k in ("task_id", "variant", "regime", "repeat", "split", "config_sha256")
        }
        if panel != "base" and c["variant"] in BASE:
            core["reference_panel"] = panel
        if c["run_id"] != "bv1_" + digest(core)[:48] or c["config_sha256"] != digest(cfg):
            errors.append("Cell/configuration identity mismatch")
        if c.get("initial_model_residency") != "approved_models_absent":
            errors.append("Cold-start declaration missing")
        blocks[panel, c["task_id"], c["regime"], c["repeat"]].append((i, c))
    if panel_order != sorted(panel_order):
        errors.append("Panels interleaved instead of contiguous approved order")
    results = {}
    for panel in chosen:
        names = PANELS[panel]
        n = len(names)
        groups: dict[str, list[list[str]]] = defaultdict(list)
        for (p, task, regime, repeat), entries in blocks.items():
            if p != panel:
                continue
            cells = [c for _, c in entries]
            order = [c["variant"] for c in cells]
            if sorted(order) != sorted(names):
                errors.append(f"{panel}: unmatched comparison block")
                continue
            indices = [i for i, _ in entries]
            if indices != list(range(indices[0], indices[0] + n)):
                errors.append(f"{panel}: comparison block not physically contiguous")
            if [c["position"] for c in cells] != list(range(n)):
                errors.append(f"{panel}: position differs from actual order")
            labels = meta[task] | {"regime": regime, "repeat": repeat}
            for axes in AXES:
                key = "/".join(f"{k}={labels[k]}" for k in axes) if axes else "all"
                groups[key].append(order)
        matrices = {}
        for key, orders in groups.items():
            b = len(orders)
            positions = Counter((v, i) for o in orders for i, v in enumerate(o))
            edges = Counter((a, z) for o in orders for a, z in zip(o, o[1:], strict=False))
            lo, hi = b // n, (b + n - 1) // n
            el, eh = lo, hi
            odd_three = n == 3 and b % 6 == 3
            if odd_three:
                el, eh = b // 3 - 1, b // 3 + 1
            pos = [[positions[v, i] for i in range(n)] for v in names]
            pred = [[edges[a, z] for z in names] for a in names]
            pv = [v for row in pos for v in row]
            ev = [edges[a, z] for a in names for z in names if a != z]
            if any(v < lo or v > hi for v in pv):
                errors.append(f"{panel}/{key}: position balance failed")
            if any(v < el or v > eh or (odd_three and v % 2) for v in ev):
                errors.append(f"{panel}/{key}: predecessor balance failed")
            matrices[key] = {
                "blocks": b,
                "integer_bounds": [lo, hi],
                "predecessor_bounds": [el, eh],
                "position": pos,
                "predecessor_successor": pred,
                "position_range": [min(pv), max(pv)],
                "carryover_range": [min(ev), max(ev)],
                "minimum_exception": "odd three-arm exact columns force even directed counts"
                if odd_three
                else None,
            }
        flat = [
            c
            for c in plan
            if ("base" if c.get("phase", "base") == "base" else c.get("panel_id")) == panel
        ]
        physical: dict[str, Counter[tuple[str, str]]] = defaultdict(Counter)
        for a, z in zip(flat, flat[1:], strict=False):
            edge = a["variant"], z["variant"]
            physical["all"][edge] += 1
            if a["regime"] == z["regime"]:
                key = "regime=" + a["regime"]
                physical[key][edge] += 1
                if a["repeat"] == z["repeat"]:
                    physical[key + "/repeat=" + str(a["repeat"])][edge] += 1
        physical_matrices = {}
        for key, counts in physical.items():
            off = [counts[a, z] for a in names for z in names if a != z]
            diagonal = [counts[a, a] for a in names]
            limits = PHYSICAL[n][
                "all" if key == "all" else "stratum" if "/repeat=" in key else "regime"
            ]
            ol, oh, dl, dh = limits
            if any(v < ol or v > oh for v in off) or any(v < dl or v > dh for v in diagonal):
                errors.append(f"{panel}/{key}: continuous predecessor balance failed")
            physical_matrices[key] = {
                "matrix": [[counts[a, z] for z in names] for a in names],
                "off_diagonal_range": [min(off), max(off)],
                "diagonal_range": [min(diagonal), max(diagonal)],
                "bounds": list(limits),
            }
        results[panel] = {
            "strategies": list(names),
            "strata": matrices,
            "actual_adjacent_predecessor_successor": physical_matrices,
            "contiguous_comparisons": True,
        }
    return {
        "passed": not errors,
        "errors": sorted(set(errors)),
        "planned": len(expected),
        "observed": len(plan),
        "missing": len(expected - set(actual)),
        "duplicates": sum(v - 1 for v in actual.values()),
        "panels": results,
        "phases": {"base": results.get("base", {})},
        "semantic_schedule_sha256": digest(plan),
        "cross_panel_comparisons_permitted": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--phase", choices=("full", "controls", *PANELS), default="full")
    parser.add_argument("--write", type=Path, required=True)
    args = parser.parse_args()
    plan = [json.loads(s) for s in args.plan.read_text().splitlines() if s.strip()]
    metadata = json.loads(args.metadata.read_text())
    if isinstance(metadata, dict):
        metadata = metadata["tasks"]
    cfg = json.loads((ROOT / "bench/configs/bench_v1/experiment.json").read_text())
    result = audit(plan, cfg, metadata, phase=args.phase)
    result["raw_schedule_sha256"] = hashlib.sha256(args.plan.read_bytes()).hexdigest()
    with args.write.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print(json.dumps({k: v for k, v in result.items() if k not in ("panels", "phases")}))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
