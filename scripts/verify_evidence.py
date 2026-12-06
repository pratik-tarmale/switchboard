"""Offline integrity and narrow credential-pattern scan (no secret values printed)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    manifest_path = ROOT / "bench/results/historical_evidence_sha256_stage3c.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, digest in manifest.items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    tracked = subprocess.check_output(
        ["git", "ls-tree", "-r", "HEAD", "bench/results", "specs"], cwd=ROOT, text=True
    )
    count = 0
    for line in tracked.splitlines():
        meta, name = line.split("\t")
        blob = meta.split()[2]
        actual = subprocess.check_output(
            ["git", "hash-object", "--", name], cwd=ROOT, text=True
        ).strip()
        assert actual == blob, f"Historical tracked evidence changed: {name}"
        count += 1
    patterns = (
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        r"\bAKIA[0-9A-Z]{16}\b",
        r"\bgh[pousr]_[A-Za-z0-9]{30,}\b",
        r"\bsk-[A-Za-z0-9_-]{24,}\b",
        r"(?i)\b(?:password|api_key|access_token|secret_key)\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']",
    )
    paths = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        text=True,
    ).splitlines()
    hits = []
    for name in paths:
        p = ROOT / name
        if p.suffix.lower() == ".pdf" or not p.is_file():
            continue
        content = p.read_text(encoding="utf-8", errors="replace")
        if any(re.search(pattern, content) for pattern in patterns):
            hits.append(name)
    assert not hits, f"Credential-pattern matches in: {hits}"
    print(
        f"PASS: {len(manifest)} SHA-256 entries; {count} HEAD blobs; "
        f"{len(paths)} files scanned, no credential-pattern matches"
    )


if __name__ == "__main__":
    main()
