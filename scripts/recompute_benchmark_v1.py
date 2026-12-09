"""Recompute journal evidence; held-out scoring is gated on reviewed bench-v1 too."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from bench.protocol.manifest import (  # noqa: E402
    require_reviewed_tag,
    rows,  # noqa: E402
    verify_freeze,
)
from bench.protocol.recompute import recompute  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--held-out", action="store_true")
    parser.add_argument("--dev-plan", type=Path)
    parser.add_argument("--base-only", action="store_true")
    parser.add_argument("--controls-only", action="store_true")
    parser.add_argument("--finalize-missing", action="store_true")
    parser.add_argument("--write", type=Path)
    parser.add_argument("--export-review", type=Path)
    args = parser.parse_args()
    require_reviewed_tag() if args.held_out else verify_freeze()
    result = recompute(
        args.output,
        held_out=args.held_out,
        finalize_missing=args.finalize_missing,
        review_output=args.export_review,
        development_plan=rows(args.dev_plan) if args.dev_plan else None,
        base_only=args.base_only,
        controls_only=args.controls_only,
    )
    if args.write:
        with args.write.open("x", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, indent=2, sort_keys=True)
            fh.write("\n")
    print(
        json.dumps(
            {
                k: v
                for k, v in result.items()
                if k in ("status", "planned", "completed", "pending", "is_simulated")
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
