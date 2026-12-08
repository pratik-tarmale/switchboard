"""Single-writer, crash-safe logical-cell journal; no automatic reruns of started cells."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bench.protocol.manifest import canonical, identity, sha


def append_event(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size:
        with path.open("rb") as prior:
            prior.seek(-1, os.SEEK_END)
            if prior.read(1) != b"\n":
                raise RuntimeError("Torn event tail requires explicit interruption recovery")
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(canonical({"utc": datetime.now(UTC).isoformat(), **value}) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def read_event_prefix(path: Path) -> tuple[list[dict[str, Any]], bool]:
    """Read complete durable lines, reporting (and never rewriting) a torn final record."""
    if not path.exists():
        return [], False
    raw = path.read_bytes()
    lines = raw.splitlines(keepends=True)
    torn = bool(lines and not lines[-1].endswith(b"\n"))
    if torn:
        lines = lines[:-1]
    output = []
    for line in lines:
        event = json.loads(line)
        if event.get("event") == "preserved_event_prefix":
            name = event["filename"]
            if Path(name).name != name:
                raise ValueError("Invalid preserved event path")
            linked = path.parent / name
            if sha(linked) != event["sha256"]:
                raise ValueError("Preserved event digest mismatch")
            prefix, old_torn = read_event_prefix(linked)
            output.extend(prefix)
            torn = torn or old_torn
        output.append(event)
    return output, torn


class Journal:
    def __init__(self, root: Path, configuration_sha256: str) -> None:
        self.root = root.resolve()
        self.configuration_sha256 = configuration_sha256
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "progress.sqlite"
        with closing(self.connect()) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cells (
                    run_id TEXT PRIMARY KEY, status TEXT NOT NULL,
                    cell_json TEXT NOT NULL, result_sha256 TEXT);
            """)
            stored = conn.execute("SELECT value FROM meta WHERE key='config'").fetchone()
            if stored and stored[0] != configuration_sha256:
                raise ValueError("Output directory belongs to another configuration")
            conn.execute("INSERT OR IGNORE INTO meta VALUES ('config', ?)", (configuration_sha256,))
        # Reconstruct portable progress on clean clones without repeating calls.
        with closing(self.connect()) as conn, conn:
            for path in sorted((self.root / "records").glob("*.json")):
                raw = json.loads(path.read_text(encoding="utf-8"))
                if raw["journal_configuration_sha256"] != configuration_sha256:
                    raise ValueError("Portable records belong to another configuration")
                cell = raw["cell"]
                if path != self.result_path(cell["run_id"]):
                    raise ValueError("Portable record filename/identity mismatch")
                conn.execute(
                    "INSERT OR IGNORE INTO cells VALUES (?, 'COMPLETE', ?, ?)",
                    (cell["run_id"], canonical(cell), sha(path)),
                )
            for path in sorted((self.root / "events").glob("*.jsonl")):
                events, _ = read_event_prefix(path)
                started = next((e for e in events if e["event"] == "cell_started"), None)
                if started is not None:
                    if started["journal_configuration_sha256"] != configuration_sha256:
                        raise ValueError("Portable events belong to another configuration")
                    cell = started["cell"]
                    conn.execute(
                        "INSERT OR IGNORE INTO cells VALUES (?, 'STARTED', ?, NULL)",
                        (cell["run_id"], canonical(cell)),
                    )

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def event_path(self, run_id: str) -> Path:
        if not run_id.startswith("bv1_") or not run_id[4:].isalnum():
            raise ValueError("Invalid run identity")
        return self.root / "events" / (run_id + ".jsonl")

    def result_path(self, run_id: str) -> Path:
        self.event_path(run_id)  # Same path validation.
        return self.root / "records" / (run_id + ".json")

    def begin(self, cell: dict[str, Any], *, is_simulated: bool | None = None) -> bool:
        run_id = cell["run_id"]
        path = self.result_path(run_id)
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status,cell_json,result_sha256 FROM cells WHERE run_id=?", (run_id,)
            ).fetchone()
            if row and json.loads(row[1]) != cell:
                raise ValueError("Run identity reused with different contents")
            if path.exists():
                payload = json.loads(path.read_text(encoding="utf-8"))
                if payload["journal_configuration_sha256"] != self.configuration_sha256:
                    raise ValueError("Result context mismatch")
                if payload["cell"] != cell:
                    raise ValueError("Result file identity mismatch")
                if row and row[2] and row[2] != sha(path):
                    raise ValueError("Completed result digest mismatch")
                conn.execute(
                    "INSERT OR REPLACE INTO cells VALUES (?, 'COMPLETE', ?, ?)",
                    (run_id, canonical(cell), sha(path)),
                )
                return False  # Adopt durable file after crash before SQLite commit.
            if row:
                raise RuntimeError(
                    "Started cell has no durable result: recover interruption explicitly"
                )
            conn.execute(
                "INSERT INTO cells VALUES (?, 'STARTED', ?, NULL)", (run_id, canonical(cell))
            )
        append_event(
            self.event_path(run_id),
            {
                "event": "cell_started",
                "cell": cell,
                "is_simulated": is_simulated,
                "journal_configuration_sha256": self.configuration_sha256,
            },
        )
        return True

    def completed(self, cell: dict[str, Any]) -> bool:
        """Skip completed cells before any model setup; require explicit lost-cell recovery."""
        if self.result_path(cell["run_id"]).exists():
            return not self.begin(cell)
        with closing(self.connect()) as conn:
            row = conn.execute(
                "SELECT status FROM cells WHERE run_id=?", (cell["run_id"],)
            ).fetchone()
        if row:
            raise RuntimeError(
                "Existing cell lacks its result; explicit interruption recovery required"
            )
        return False

    def finish(self, cell: dict[str, Any], result: dict[str, Any]) -> None:
        with closing(self.connect()) as conn:
            row = conn.execute(
                "SELECT cell_json FROM cells WHERE run_id=?", (cell["run_id"],)
            ).fetchone()
        if row is None or json.loads(row[0]) != cell:
            raise ValueError("Finish requires the matching previously claimed cell")
        payload = {
            **result,
            "cell": cell,
            "journal_configuration_sha256": self.configuration_sha256,
        }
        path = self.result_path(cell["run_id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if json.loads(path.read_text(encoding="utf-8")) != payload:
                raise ValueError("Never overwrite a completed result")
        else:
            # A unique temp file remains evidence if interrupted; the final rename
            # is atomic. Whole-batch OS lease excludes concurrent writers.
            temp = path.with_suffix(".json.partial")
            with temp.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(canonical(payload) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
            if os.name != "nt":
                fd = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        with closing(self.connect()) as conn, conn:
            conn.execute(
                "UPDATE cells SET status='COMPLETE',result_sha256=? WHERE run_id=?",
                (sha(path), cell["run_id"]),
            )

    def recover_interrupted(self) -> int:
        """Seal lost started cells as infra failure; never silently replay an uncertain LLM call."""
        with closing(self.connect()) as conn:
            pending = conn.execute("SELECT cell_json FROM cells WHERE status='STARTED'").fetchall()
        count = 0
        for (encoded,) in pending:
            cell = json.loads(encoded)
            if self.result_path(cell["run_id"]).exists():
                self.begin(cell)  # Adopt the already finished durable raw record.
                continue
            partial = self.result_path(cell["run_id"]).with_suffix(".json.partial")
            if partial.exists():
                # Preserve any interrupted write under a content-addressed name.
                preserved = partial.with_name(partial.name + "." + sha(partial)[:16])
                if preserved.exists():
                    raise RuntimeError("Partial recovery evidence already exists")
                partial.rename(preserved)
            events = self.event_path(cell["run_id"])
            prefix, torn = read_event_prefix(events)
            modes = [e["is_simulated"] for e in prefix if isinstance(e.get("is_simulated"), bool)]
            if not modes:
                modes = [
                    e["resources"]["is_simulated"] for e in prefix if e.get("event") == "preflight"
                ]
            if len(set(modes)) > 1:
                raise ValueError("Conflicting simulation/live provenance in interrupted cell")
            if torn:
                preserved_events = events.with_name(events.name + ".torn." + sha(events)[:16])
                if preserved_events.exists():
                    raise RuntimeError("Torn event preservation path already exists")
                digest = sha(events)
                events.rename(preserved_events)
                append_event(
                    events,
                    {
                        "event": "preserved_event_prefix",
                        "filename": preserved_events.name,
                        "sha256": digest,
                    },
                )
            append_event(events, {"event": "interruption_sealed"})
            self.finish(
                cell,
                {
                    "status": "INFRA_INTERRUPTED",
                    "artifact": None,
                    "measured_latency_ms": None,
                    "is_simulated": modes[0] if modes else None,
                },
            )
            count += 1
        return count

    def verify(self) -> list[dict[str, Any]]:
        output = []
        with closing(self.connect()) as conn:
            for run_id, status, encoded, digest in conn.execute(
                "SELECT * FROM cells ORDER BY run_id"
            ):
                if status != "COMPLETE":
                    continue
                path = self.result_path(run_id)
                assert sha(path) == digest, run_id
                payload = json.loads(path.read_text(encoding="utf-8"))
                assert payload["cell"] == json.loads(encoded)
                assert identity(payload["cell"]) == identity(json.loads(encoded))
                output.append(payload)
        return output
