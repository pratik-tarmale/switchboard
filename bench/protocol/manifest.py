"""Content-addressed plans and an explicit preregistration/tag execution gate."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import random
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FROZEN = ROOT / "bench/configs/bench_v1"
DATASET = ROOT / "bench/datasets/v1.0.0"
DATASET_SHA = "834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212"


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha(path: Path, *, normalize_source: bool = False) -> str:
    raw = path.read_bytes()
    if normalize_source:
        raw = raw.replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def identity(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def config() -> dict[str, Any]:
    return dict(json.loads((FROZEN / "experiment.json").read_text(encoding="utf-8")))


def rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]


def build_plan(task_ids: list[str], cfg: dict[str, Any], *, split: str) -> list[dict[str, Any]]:
    """Order depends only on opaque IDs and declared seeds, never task contents or labels."""
    ordered = sorted(task_ids)
    random.Random(cfg["ordering_seed"]).shuffle(ordered)
    variants = sorted(cfg["variants"])
    random.Random(cfg["ordering_seed"] + 1).shuffle(variants)
    records: list[dict[str, Any]] = []
    block = 0
    for repeat in range(cfg["timing_repeats"]):
        for index, task_id in enumerate(ordered):
            regimes = list(cfg["regimes"])
            if (index + repeat) % 2:
                regimes.reverse()
            for regime in regimes:
                offset = block % len(variants)
                for position, variant in enumerate(variants[offset:] + variants[:offset]):
                    cell = {
                        "task_id": task_id,
                        "variant": variant,
                        "regime": regime,
                        "repeat": repeat,
                        "split": split,
                        "config_sha256": identity(cfg),
                    }
                    records.append(
                        {
                            **cell,
                            "run_id": "bv1_" + identity(cell)[:48],
                            "sequence": len(records),
                            "block": block,
                            "position": position,
                            "model_seed": cfg["model_seed"],
                        }
                    )
                block += 1
    return records


def verify_dataset() -> None:
    assert sha(DATASET / "SHA256SUMS.json") == DATASET_SHA, "Dataset manifest changed"
    manifest = json.loads((DATASET / "SHA256SUMS.json").read_text())
    for name, digest in manifest["files"].items():
        assert sha(DATASET / name) == digest, f"Dataset changed: {name}"


def python_inventory(root: Path) -> list[str]:
    return sorted(
        {
            p.relative_to(root).as_posix()
            for folder in ("src", "bench")
            for p in (root / folder).rglob("*.py")
        }
        | {p.name for p in root.glob("*.py")}
    )


def verify_locked_environment(root: Path = ROOT) -> dict[str, str]:
    lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    packages = {p["name"]: p for p in lock["package"]}
    pending = [d["name"] for d in packages["switchboard"]["dependencies"]]
    verified: dict[str, str] = {}
    while pending:
        name = pending.pop()
        if name in verified:
            continue
        package = packages[name]
        actual = importlib.metadata.version(name)
        if actual != package["version"]:
            raise ValueError(f"Installed dependency differs from uv.lock: {name}")
        verified[name] = actual
        pending.extend(d["name"] for d in package.get("dependencies", []))
    return verified


def verify_freeze(*, root: Path = ROOT) -> dict[str, Any]:
    if sys.flags.optimize:
        raise PermissionError("Integrity checks require Python assertions enabled")
    manifest = json.loads((root / "bench/configs/bench_v1/freeze_manifest.json").read_text())
    for name, entry in manifest["files"].items():
        assert sha(root / name, normalize_source=entry["canonical_lf"]) == entry["sha256"], name
    if python_inventory(root) != manifest["python_inventory"]:
        raise ValueError("Python import inventory changed; extra/missing source is not frozen")
    verify_locked_environment(root)
    verify_dataset()
    cfg = config()
    calibration = ROOT / cfg["calibration_path"]
    assert sha(calibration) == cfg["calibration_sha256"], "Calibration changed"
    actual = rows(FROZEN / "runs.jsonl")
    expected = build_plan(
        [r["task_id"] for r in rows(DATASET / "held_out/tasks.jsonl")], cfg, split="held_out"
    )
    assert actual == expected, "Run plan is not the frozen counterbalanced matrix"
    assert len(actual) == 4752 and len({r["run_id"] for r in actual}) == 4752
    return dict(manifest)


def require_reviewed_tag() -> None:
    """Reject before any input activation or model/network construction. Never create a tag."""

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()

    try:
        if git("cat-file", "-t", "refs/tags/bench-v1") != "tag":
            raise PermissionError("bench-v1 must be a reviewed annotated tag")
        if git("rev-parse", "bench-v1^{commit}") != git("rev-parse", "HEAD"):
            raise PermissionError("Execution HEAD must equal reviewed bench-v1")
        frozen = "bench/configs/bench_v1/freeze_manifest.json"
        tagged = subprocess.check_output(["git", "show", f"bench-v1:{frozen}"], cwd=ROOT)
        if tagged != (ROOT / frozen).read_bytes():
            raise PermissionError("Working freeze differs from tagged preregistration")
    except subprocess.CalledProcessError as exc:
        raise PermissionError(
            "Held-out execution requires reviewed annotated bench-v1; absent"
        ) from exc
    verify_freeze()
