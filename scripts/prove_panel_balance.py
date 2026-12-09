"""Finite independent proof of the odd three-arm balance exception."""

from __future__ import annotations

import argparse
import itertools
import json
from collections import Counter
from pathlib import Path


def prove(blocks: int) -> dict[str, object]:
    permutations = list(itertools.permutations(range(3)))
    best = blocks
    witness: list[int] = []
    feasible = 0
    for choices in itertools.combinations_with_replacement(range(6), blocks):
        pos = Counter((v, i) for k in choices for i, v in enumerate(permutations[k]))
        if any(pos[v, i] != blocks // 3 for v in range(3) for i in range(3)):
            continue
        feasible += 1
        edges = Counter(
            (a, b)
            for k in choices
            for a, b in zip(permutations[k], permutations[k][1:], strict=False)
        )
        deviation = max(
            abs(edges[a, b] - blocks // 3) for a in range(3) for b in range(3) if a != b
        )
        if deviation < best:
            best, witness = deviation, list(choices)
    assert best == 1
    return {
        "blocks": blocks,
        "exact_position_count": blocks // 3,
        "balanced_position_multisets": feasible,
        "minimum_max_predecessor_deviation": best,
        "optimal_predecessor_bounds": [blocks // 3 - 1, blocks // 3 + 1],
        "witness_permutation_indices": witness,
        "permutations": permutations,
        "argument": (
            "Exact columns force forward/reverse counts a,b with a+b=k. "
            "Directed counts 2a,2b cannot equal odd k. Nearest even counts attain k-1,k+1."
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--write", type=Path, default=Path("bench/results/stage6d2/mathematical_balance_proof.json")
    )
    args = parser.parse_args()
    result = {
        "three_arm_exceptions": [prove(3), prove(9)],
        "other_integer_remainders": (
            "Equality in m bins requires m|N; otherwise floor(N/m),ceil(N/m) is optimal. "
            "Physical self/nonself exposure classes attain their bounds separately."
        ),
    }
    path = args.write
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(json.dumps(result))
