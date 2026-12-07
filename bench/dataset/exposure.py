"Pinned historical exposure quarantine, including earlier diagnostic literals."

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import unicodedata
from pathlib import Path
from typing import Any

LEGACY_HEAD = "3cec5c8f586e8c10b102d1f67b66abd5d31b7327"
REPO = Path(__file__).resolve().parents[2]
SNAPSHOT_SHA256 = "6034fb29f6d8c97166bb7a9807c1608bb502a7fff7ec7c1af4dfb40be9bf5f21"


def fingerprint(text: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return hashlib.sha256(normalized.encode("utf-8", errors="surrogatepass")).hexdigest()


def collect_prior_exposure() -> dict[str, Any]:
    "Read pinned Git blobs, never current held-out authoring or model endpoints."
    available = subprocess.run(
        ["git", "cat-file", "-e", f"{LEGACY_HEAD}^{{commit}}"], cwd=REPO, capture_output=True
    )
    if available.returncode != 0:
        # Shallow CI checkouts can omit Stage 5C; use only its pinned snapshot.
        snapshot = REPO / "bench/datasets/v1.0.0/historical_exposure_fingerprints.json"
        raw = snapshot.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SNAPSHOT_SHA256:
            raise ValueError("Historical quarantine snapshot differs from the pinned digest")
        loaded: dict[str, Any] = json.loads(raw)
        return loaded
    names = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", LEGACY_HEAD, "src", "tests", "bench"],
        cwd=REPO,
        text=True,
    ).splitlines()
    values: set[str] = set()
    files = []

    def walk_json(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"query", "text", "prompt"} and isinstance(item, str) and len(item) >= 20:
                    values.add(item)
                walk_json(item)
        elif isinstance(value, list):
            for item in value:
                walk_json(item)

    for name in names:
        if Path(name).suffix not in {".py", ".json", ".jsonl"}:
            continue
        raw = subprocess.check_output(["git", "show", f"{LEGACY_HEAD}:{name}"], cwd=REPO)
        text = raw.decode("utf-8")
        files.append({"path": name, "git_blob_sha256": hashlib.sha256(raw).hexdigest()})
        if name.endswith(".py"):
            for node in ast.walk(ast.parse(text)):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and len(node.value) >= 20
                ):
                    values.add(node.value)
        else:
            for value in (
                [json.loads(line) for line in text.splitlines() if line]
                if name.endswith(".jsonl")
                else [json.loads(text)]
            ):
                walk_json(value)
    return {
        "source_commit": LEGACY_HEAD,
        "normalization": "NFKC, casefold, whitespace collapse",
        "scope": (
            "Prior source literals >=20 characters and structured "
            "query/text/prompt fields; not a count of unique "
            "calibration tasks."
        ),
        "files": files,
        "fingerprints": sorted({fingerprint(value) for value in values}),
    }
