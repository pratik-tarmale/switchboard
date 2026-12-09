"""Pre-execution phase-specific ordering; consumes metadata, never queries or scores."""

from __future__ import annotations

import random
from collections import defaultdict
from typing import Any


def williams(n: int) -> list[list[int]]:
    row = [0]
    for i in range(1, n):
        row.append((i + 1) // 2 if i % 2 else n - i // 2)
    result = [[(x + shift) % n for x in row] for shift in range(n)]
    return result + [r[::-1] for r in result] if n % 2 else result


def base_blocks(
    task_ids: list[str], cfg: dict[str, Any], metadata: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    by_id = {r["task_id"]: r for r in metadata}
    families: dict[str, set[str]] = defaultdict(set)
    members: dict[str, list[str]] = defaultdict(list)
    for r in metadata:
        if r["task_id"] not in task_ids:
            continue
        families[r["major_category"]].add(r["family_id"])
        members[r["family_id"]].append(r["task_id"])
    selected = [
        by_id.get(t, dict(task_id=t, family_id=t, major_category="synthetic"))
        for t in sorted(task_ids)
    ]
    names = list("ABCDEF")
    random.Random(cfg["ordering_seed"] + 1).shuffle(names)
    # An Euler trail over two copies of every directed row-to-row edge.
    # Deleting 3->0 gives 72 vertices, 12 of each row, starting 0 and ending 3.
    adj = {i: [j for j in range(6) for _ in range(2)] for i in range(6)}
    adj[3].remove(0)
    stack, trail = [0], []
    while stack:
        v = stack[-1]
        if adj[v]:
            stack.append(adj[v].pop())
        else:
            trail.append(stack.pop())
    trail.reverse()
    shifts = list(range(6))
    random.Random(cfg["ordering_seed"] + 2).shuffle(shifts)
    result = []
    stratum = 0
    for repeat in range(cfg["timing_repeats"]):
        regimes = list(cfg["regimes"])
        if repeat % 2:
            regimes.reverse()
        for regime in regimes:
            buckets: dict[int, list[dict[str, Any]]] = defaultdict(list)
            for m in selected:
                f = (
                    sorted(families[m["major_category"]]).index(m["family_id"])
                    if m["task_id"] in by_id
                    else 0
                )
                j = (
                    sorted(members[m["family_id"]]).index(m["task_id"])
                    if m["task_id"] in by_id
                    else 0
                )
                row = (f + j + 2 * repeat + 3 * cfg["regimes"].index(regime)) % 6
                buckets[row].append(m)
            for k, values in buckets.items():
                random.Random(
                    cfg["ordering_seed"] + 100 * repeat + 10 * cfg["regimes"].index(regime) + k
                ).shuffle(values)
            if len(selected) == 72 and all(len(buckets[k]) == 12 for k in range(6)):
                row_order = [(v + shifts[stratum]) % 6 for v in trail]
            else:
                row_order = [k for k in sorted(buckets) for _ in buckets[k]]
            for row in row_order:
                m = buckets[row].pop()
                result.append(
                    {
                        "task_id": m["task_id"],
                        "regime": regime,
                        "repeat": repeat,
                        "order": [names[x] for x in williams(6)[row]],
                        "phase": "base",
                    }
                )
            stratum += 1
    return result


def full_blocks(
    task_ids: list[str], cfg: dict[str, Any], allocation: dict[str, Any]
) -> list[dict[str, Any]]:
    result = base_blocks(task_ids, cfg, allocation["tasks"])
    for panel_index, panel in enumerate(allocation["panels"]):
        result.extend(panel_blocks(task_ids, cfg, allocation["tasks"], panel, panel_index))
    return result


def panel_blocks(
    task_ids: list[str],
    cfg: dict[str, Any],
    metadata: list[dict[str, Any]],
    panel: dict[str, Any],
    panel_index: int,
) -> list[dict[str, Any]]:
    selected = [r for r in metadata if r["task_id"] in task_ids]
    known = {r["task_id"] for r in selected}
    selected += [
        dict(task_id=t, family_id=t, major_category="synthetic")
        for t in sorted(task_ids)
        if t not in known
    ]
    selected.sort(key=lambda r: r["task_id"])
    categories = sorted({r["major_category"] for r in selected})
    families = {
        c: sorted({r["family_id"] for r in selected if r["major_category"] == c})
        for c in categories
    }
    members = {
        f: sorted(r["task_id"] for r in selected if r["family_id"] == f)
        for fs in families.values()
        for f in fs
    }
    names = sorted(panel["strategies"])
    random.Random(cfg["ordering_seed"] + 1000 * (panel_index + 1)).shuffle(names)
    n = len(names)
    design = williams(n)
    starts = {2: [0, 1, 0, 1, 0, 1], 3: [0, 2, 0, 1, 2, 1], 4: [0, 1, 2, 1, 3, 0]}[n]
    matching_indices = [0, 2, 0, 1, 2, 1]
    matchings = [[1, 0, 3, 2], [2, 3, 0, 1], [3, 2, 1, 0]]
    result = []
    stratum = 0
    for repeat in range(cfg["timing_repeats"]):
        regimes = list(cfg["regimes"])
        if repeat % 2:
            regimes.reverse()
        for regime in regimes:
            g = cfg["regimes"].index(regime)
            buckets: dict[int, list[str]] = defaultdict(list)
            for m in selected:
                c = categories.index(m["major_category"])
                f = families[m["major_category"]].index(m["family_id"])
                j = members[m["family_id"]].index(m["task_id"])
                if n == 2:
                    row = (f + j + repeat + g) % 2
                elif n == 3:
                    row = (f + j + repeat) % 3 + 3 * ((f + repeat + g) % 2)
                else:
                    row = (c + f + j + repeat + 2 * g) % 4
                buckets[row].append(m["task_id"])
            for k, values in buckets.items():
                random.Random(
                    cfg["ordering_seed"] + 10000 * (panel_index + 1) + 100 * repeat + 10 * g + k
                ).shuffle(values)
            if len(selected) == 72:
                size = len(design)
                copies = 72 // (size * size)
                adj = {i: [j for j in range(size) for _ in range(copies)] for i in range(size)}
                if n == 4:
                    matching = matchings[matching_indices[stratum]]
                    for i in range(4):
                        a = design[i][-1]
                        adj[i].extend([a, matching[a]])
                start = starts[stratum]
                source = next(i for i, row in enumerate(design) if row[0] == start)
                sink = next(i for i, row in enumerate(design) if row[-1] == start and i != source)
                adj[sink].remove(source)
                stack, trail = [source], []
                while stack:
                    v = stack[-1]
                    if adj[v]:
                        stack.append(adj[v].pop())
                    else:
                        trail.append(stack.pop())
                row_order = trail[::-1]
                assert len(row_order) == 72
            else:
                row_order = [k for k in sorted(buckets) for _ in buckets[k]]
            for row in row_order:
                task = buckets[row].pop()
                result.append(
                    dict(
                        task_id=task,
                        regime=regime,
                        repeat=repeat,
                        order=[names[i] for i in design[row]],
                        phase="controls",
                        panel_id=panel["panel_id"],
                    )
                )
            stratum += 1
    return result
