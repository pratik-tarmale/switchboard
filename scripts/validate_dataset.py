"Validate a frozen candidate without executing workflows or model inference."

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bench.dataset.validate import validate_dataset, write_hash_manifest  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("bench/datasets/v1.0.0"))
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--create-manifest", action="store_true", help="Only during candidate construction"
    )
    args = parser.parse_args()
    if args.create_manifest:
        if (args.dataset / "SHA256SUMS.json").exists():
            raise FileExistsError("Existing integrity manifests are never silently replaced")
        write_hash_manifest(args.dataset)
    result = validate_dataset(args.dataset)
    if args.output:
        args.output.write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(
        json.dumps({key: value for key, value in result.items() if key != "duplicates"}, indent=2)
    )


if __name__ == "__main__":
    main()
