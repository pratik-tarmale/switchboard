"""Atomic WAL-mode SQLite workflow checkpoint store for Stage 5A."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, StrictInt, ValidationError, field_validator, model_validator

from switchboard.config import SwitchboardConfig
from switchboard.contracts import (
    ModelTier,
    ResidencyRegime,
    RoutingStrategyId,
    StrictContractModel,
)
from switchboard.planner.contracts import (
    MAX_TOTAL_WORKFLOW_ATTEMPTS,
    MAX_WORKFLOW_STEPS,
    StepAttemptRecord,
    StepLifecycleState,
    WorkflowDefinition,
    WorkflowExecutionState,
    WorkflowInput,
    WorkflowLifecycleState,
)

CHECKPOINT_SCHEMA_VERSION = "switchboard.checkpoint.v1"

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{24,}\b"),
    re.compile(
        r"(?i)\b(?:password|api_key|access_token|secret_key)\s*[:=]\s*[\"'][^\"'\s]{12,}[\"']"
    ),
)

_REQUIRED_RUN_COLUMNS = frozenset(
    {
        "run_id",
        "schema_version",
        "workflow_kind",
        "plan_hash",
        "corpus_hash",
        "small_model_digest",
        "large_model_digest",
        "residency_regime",
        "routing_strategy",
        "fixed_model_tier",
        "cached_request_tier",
        "pending_escalation_category",
        "lifecycle_state",
        "terminal_outcome",
        "terminal_reason",
        "prior_elapsed_ns",
        "total_routing_wall_ns",
        "total_escalations",
        "total_attempts_used",
        "step_budget",
        "attempt_budget",
        "escalation_budget",
        "workflow_input_json",
        "execution_order_json",
        "state_json",
        "state_sha256",
        "updated_utc",
    }
)


class CheckpointError(Exception):
    """Base error for durable workflow checkpointing and recovery."""


class CheckpointNotFoundError(CheckpointError):
    """Raised when attempting to resume a missing workflow run ID."""


class CheckpointCompatibilityError(CheckpointError):
    """Raised on unsupported checkpoint schema versions or incompatible DB schemas."""


class CheckpointCorruptionError(CheckpointError):
    """Raised on malformed, tampered, truncated, or invalid checkpoint state."""


class CheckpointMismatchError(CheckpointError):
    """Raised when a checkpoint identity, plan hash, digest, or contract mismatches."""


class CheckpointIntegrityError(CheckpointError):
    """Raised when attempting non-monotonic or conflicting overwrites of committed state."""


class CheckpointSecurityError(CheckpointError):
    """Raised if sensitive credential patterns appear in checkpoint payloads."""


class CheckpointConcurrencyError(CheckpointError):
    """Raised when another active execution already holds an exclusive run lease."""


_CLAIM_REGISTRY_LOCK = threading.Lock()
_ACTIVE_IN_PROCESS_CLAIMS: set[tuple[Path, str]] = set()


def _lock_file_nonblocking(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _assert_no_secrets(serialized: str) -> None:
    for pattern in _SECRET_PATTERNS:
        if pattern.search(serialized):
            raise CheckpointSecurityError(
                "Refusing to persist credential-like content in workflow checkpoint."
            )


class WorkflowCheckpoint(StrictContractModel):
    """Verified durable workflow checkpoint snapshot."""

    schema_version: str = CHECKPOINT_SCHEMA_VERSION
    workflow_input: WorkflowInput
    state: WorkflowExecutionState
    corpus_hash: str | None = None
    small_model_digest: str
    large_model_digest: str
    residency_regime: ResidencyRegime
    cached_request_tier: ModelTier | None = None
    pending_escalation_category: str | None = Field(default=None, min_length=1, max_length=64)
    prior_elapsed_ns: StrictInt = Field(default=0, ge=0)
    total_attempts_used: StrictInt = Field(default=0, ge=0, le=MAX_TOTAL_WORKFLOW_ATTEMPTS)
    step_budget: StrictInt = Field(ge=1, le=MAX_WORKFLOW_STEPS)
    attempt_budget: StrictInt = Field(ge=1, le=MAX_TOTAL_WORKFLOW_ATTEMPTS)
    escalation_budget: StrictInt = Field(ge=0, le=MAX_WORKFLOW_STEPS)

    @field_validator("schema_version")
    @classmethod
    def _validate_schema_version(cls, value: str) -> str:
        if value != CHECKPOINT_SCHEMA_VERSION:
            raise ValueError(f"Unsupported checkpoint schema version: {value!r}")
        return value

    @field_validator("corpus_hash")
    @classmethod
    def _validate_optional_hash(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("corpus_hash must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @field_validator("small_model_digest", "large_model_digest")
    @classmethod
    def _validate_digest(cls, value: str) -> str:
        normalized = value.lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("model digest must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> WorkflowCheckpoint:
        if self.state.run_id != self.workflow_input.run_id:
            raise ValueError("Checkpoint run_id mismatch between workflow_input and state")
        if self.state.workflow_kind != self.workflow_input.workflow_kind:
            raise ValueError("Checkpoint workflow_kind mismatch between workflow_input and state")
        actual_attempts = sum(len(rec.attempts) for rec in self.state.step_states.values())
        if self.total_attempts_used != actual_attempts:
            raise ValueError(
                f"total_attempts_used ({self.total_attempts_used}) != "
                f"recorded attempt count ({actual_attempts})"
            )
        if self.cached_request_tier is not None:
            if self.state.routing_strategy != RoutingStrategyId.F:
                raise ValueError("cached_request_tier is only valid for Strategy F checkpoints")
            for rec in self.state.step_states.values():
                for att in rec.attempts:
                    if (
                        att.routing_decision is not None
                        and att.routing_decision.selected_tier != self.cached_request_tier
                    ):
                        raise ValueError(
                            "Strategy F cached_request_tier conflicts with committed attempt tier"
                        )
        if self.pending_escalation_category is not None and not any(
            rec.state == StepLifecycleState.ESCALATION_PENDING
            for rec in self.state.step_states.values()
        ):
            raise ValueError(
                "pending_escalation_category requires an ESCALATION_PENDING step state"
            )
        return self

    def digest_hex(self) -> str:
        """Compute canonical SHA-256 integrity digest covering run state and identity metadata."""
        envelope = {
            "schema_version": self.schema_version,
            "workflow_input": self.workflow_input.model_dump(mode="json"),
            "state": self.state.model_dump(mode="json"),
            "corpus_hash": self.corpus_hash,
            "small_model_digest": self.small_model_digest,
            "large_model_digest": self.large_model_digest,
            "residency_regime": self.residency_regime.value,
            "cached_request_tier": (
                self.cached_request_tier.value if self.cached_request_tier is not None else None
            ),
            "pending_escalation_category": self.pending_escalation_category,
            "prior_elapsed_ns": self.prior_elapsed_ns,
            "total_attempts_used": self.total_attempts_used,
            "step_budget": self.step_budget,
            "attempt_budget": self.attempt_budget,
            "escalation_budget": self.escalation_budget,
        }
        return hashlib.sha256(_canonical_json(envelope).encode("utf-8")).hexdigest()


class SQLiteCheckpointStore:
    """WAL-mode transactional SQLite persistence for Switchboard workflow checkpoints."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        synchronous_mode: Literal["FULL", "NORMAL"] = "FULL",
    ) -> None:
        # All workers must derive the same lock filename for a symlink/relative
        # alias of a database, as well as the same in-process claim key.
        self._db_path = Path(db_path).resolve()
        self._synchronous_mode: Literal["FULL", "NORMAL"] = synchronous_mode
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def synchronous_mode(self) -> Literal["FULL", "NORMAL"]:
        return self._synchronous_mode

    @contextmanager
    def claim_run(self, run_id: str) -> Iterator[None]:
        """Acquire an exclusive process-local and OS kernel advisory lease for ``run_id``.

        Prevents two live workers from concurrently resuming or executing the same ``run_id``.
        OS kernel file locks release automatically upon abrupt termination (e.g. ``kill -9``).
        """
        claim_key = (self._db_path.resolve(), run_id)
        with _CLAIM_REGISTRY_LOCK:
            if claim_key in _ACTIVE_IN_PROCESS_CLAIMS:
                raise CheckpointConcurrencyError(
                    f"Run '{run_id}' already has an active in-process execution lease."
                )
            _ACTIVE_IN_PROCESS_CLAIMS.add(claim_key)

        lock_hash = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:16]
        lock_path = self._db_path.parent / f".{self._db_path.name}.{lock_hash}.run.lock"
        fd: int | None = None
        os_locked = False
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
            try:
                _lock_file_nonblocking(fd)
                os_locked = True
            except OSError as exc:
                raise CheckpointConcurrencyError(
                    f"Run '{run_id}' is currently locked by another active worker process."
                ) from exc
            yield
        finally:
            if fd is not None:
                if os_locked:
                    with suppress(OSError):
                        _unlock_file(fd)
                os.close(fd)
            with _CLAIM_REGISTRY_LOCK:
                _ACTIVE_IN_PROCESS_CLAIMS.discard(claim_key)

    def close(self) -> None:
        """No-op hook: connections close cleanly after every atomic transaction."""

    def __enter__(self) -> SQLiteCheckpointStore:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(self._db_path, isolation_level=None, timeout=5.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(f"PRAGMA synchronous={self._synchronous_mode}")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=5000")
            return conn
        except sqlite3.DatabaseError as exc:
            raise CheckpointCorruptionError(f"Failed to open SQLite DB: {exc}") from exc

    def _initialize_schema(self) -> None:
        with closing(self._connect()) as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing_tables = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "checkpoint_schema" in existing_tables:
                    row = conn.execute(
                        "SELECT schema_version FROM checkpoint_schema WHERE id = 1"
                    ).fetchone()
                    if row is None or row["schema_version"] != CHECKPOINT_SCHEMA_VERSION:
                        found = None if row is None else row["schema_version"]
                        raise CheckpointCompatibilityError(
                            f"Incompatible checkpoint schema version: {found!r} "
                            f"(expected {CHECKPOINT_SCHEMA_VERSION!r})"
                        )
                elif existing_tables:
                    raise CheckpointCompatibilityError(
                        "Existing SQLite database missing Switchboard checkpoint_schema metadata."
                    )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS checkpoint_schema (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        schema_version TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO checkpoint_schema (id, schema_version)
                    VALUES (1, ?)
                    """,
                    (CHECKPOINT_SCHEMA_VERSION,),
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_runs (
                        run_id TEXT PRIMARY KEY,
                        schema_version TEXT NOT NULL,
                        workflow_kind TEXT NOT NULL,
                        plan_hash TEXT NOT NULL,
                        corpus_hash TEXT,
                        small_model_digest TEXT NOT NULL,
                        large_model_digest TEXT NOT NULL,
                        residency_regime TEXT NOT NULL,
                        routing_strategy TEXT,
                        fixed_model_tier TEXT,
                        cached_request_tier TEXT,
                        pending_escalation_category TEXT,
                        lifecycle_state TEXT NOT NULL,
                        terminal_outcome TEXT,
                        terminal_reason TEXT,
                        prior_elapsed_ns INTEGER NOT NULL,
                        total_routing_wall_ns INTEGER NOT NULL,
                        total_escalations INTEGER NOT NULL,
                        total_attempts_used INTEGER NOT NULL,
                        step_budget INTEGER NOT NULL,
                        attempt_budget INTEGER NOT NULL,
                        escalation_budget INTEGER NOT NULL,
                        workflow_input_json TEXT NOT NULL,
                        execution_order_json TEXT NOT NULL,
                        state_json TEXT NOT NULL,
                        state_sha256 TEXT NOT NULL,
                        updated_utc TEXT NOT NULL
                    )
                    """
                )
                cols = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(workflow_runs)").fetchall()
                }
                missing = _REQUIRED_RUN_COLUMNS - cols
                if missing:
                    raise CheckpointCompatibilityError(
                        f"Incompatible workflow_runs table missing columns: {sorted(missing)}"
                    )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_steps (
                        run_id TEXT NOT NULL,
                        step_id TEXT NOT NULL,
                        step_order INTEGER NOT NULL,
                        step_kind TEXT NOT NULL,
                        state TEXT NOT NULL,
                        attempt_count INTEGER NOT NULL,
                        final_output_json TEXT,
                        PRIMARY KEY (run_id, step_id),
                        FOREIGN KEY (run_id) REFERENCES workflow_runs(run_id) ON DELETE CASCADE
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workflow_step_attempts (
                        run_id TEXT NOT NULL,
                        step_id TEXT NOT NULL,
                        attempt_number INTEGER NOT NULL,
                        final_state TEXT NOT NULL,
                        executor_kind TEXT NOT NULL,
                        model_tag TEXT,
                        routing_decision_json TEXT,
                        cost_summary_json TEXT,
                        validator_passed INTEGER,
                        validator_message TEXT,
                        error_json TEXT,
                        duration_ns INTEGER NOT NULL,
                        attempt_json TEXT NOT NULL,
                        PRIMARY KEY (run_id, step_id, attempt_number),
                        FOREIGN KEY (run_id, step_id)
                            REFERENCES workflow_steps(run_id, step_id)
                            ON DELETE CASCADE
                    )
                    """
                )
                conn.execute("COMMIT")
            except (CheckpointCompatibilityError, CheckpointCorruptionError):
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            except sqlite3.DatabaseError as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise CheckpointCorruptionError(
                    f"SQLite schema initialization failed: {exc}"
                ) from exc

    def _verify_schema_live(self, conn: sqlite3.Connection) -> None:
        try:
            row = conn.execute(
                "SELECT schema_version FROM checkpoint_schema WHERE id = 1"
            ).fetchone()
        except sqlite3.DatabaseError as exc:
            raise CheckpointCompatibilityError(
                f"Missing checkpoint_schema metadata: {exc}"
            ) from exc
        if row is None or row["schema_version"] != CHECKPOINT_SCHEMA_VERSION:
            found = None if row is None else row["schema_version"]
            raise CheckpointCompatibilityError(
                f"Incompatible checkpoint schema version: {found!r} "
                f"(expected {CHECKPOINT_SCHEMA_VERSION!r})"
            )

    def has_checkpoint(self, run_id: str) -> bool:
        """Return True if a checkpoint row exists for ``run_id``."""
        with closing(self._connect()) as conn:
            self._verify_schema_live(conn)
            row = conn.execute("SELECT 1 FROM workflow_runs WHERE run_id = ?", (run_id,)).fetchone()
            return row is not None

    def save_checkpoint(
        self,
        checkpoint: WorkflowCheckpoint,
        *,
        after_write_before_commit: Callable[[], None] | None = None,
    ) -> bool:
        """Atomically persist checkpoint state. Returns False if identical state already stored."""
        state = checkpoint.state
        wf_in = checkpoint.workflow_input
        workflow_input_json = _canonical_json(wf_in.model_dump(mode="json"))
        execution_order_json = _canonical_json(list(state.execution_order))
        state_json = _canonical_json(state.model_dump(mode="json"))
        _assert_no_secrets(workflow_input_json)
        _assert_no_secrets(state_json)
        digest = checkpoint.digest_hex()
        now_utc = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

        with closing(self._connect()) as conn:
            self._verify_schema_live(conn)
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM workflow_runs WHERE run_id = ?", (state.run_id,)
                ).fetchone()
                if existing is not None:
                    if existing["schema_version"] != CHECKPOINT_SCHEMA_VERSION:
                        raise CheckpointCompatibilityError(
                            f"Existing checkpoint schema mismatch: {existing['schema_version']!r}"
                        )
                    if hmac.compare_digest(str(existing["state_sha256"]), digest):
                        conn.execute("ROLLBACK")
                        return False
                    self._validate_monotonic_overwrite(conn, existing, checkpoint)

                conn.execute(
                    """
                    INSERT INTO workflow_runs (
                        run_id, schema_version, workflow_kind, plan_hash, corpus_hash,
                        small_model_digest, large_model_digest, residency_regime,
                        routing_strategy, fixed_model_tier, cached_request_tier,
                        pending_escalation_category, lifecycle_state, terminal_outcome,
                        terminal_reason, prior_elapsed_ns, total_routing_wall_ns,
                        total_escalations, total_attempts_used, step_budget,
                        attempt_budget, escalation_budget, workflow_input_json,
                        execution_order_json, state_json, state_sha256, updated_utc
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    ON CONFLICT(run_id) DO UPDATE SET
                        cached_request_tier = excluded.cached_request_tier,
                        pending_escalation_category = excluded.pending_escalation_category,
                        lifecycle_state = excluded.lifecycle_state,
                        terminal_outcome = excluded.terminal_outcome,
                        terminal_reason = excluded.terminal_reason,
                        prior_elapsed_ns = excluded.prior_elapsed_ns,
                        total_routing_wall_ns = excluded.total_routing_wall_ns,
                        total_escalations = excluded.total_escalations,
                        total_attempts_used = excluded.total_attempts_used,
                        execution_order_json = excluded.execution_order_json,
                        state_json = excluded.state_json,
                        state_sha256 = excluded.state_sha256,
                        updated_utc = excluded.updated_utc
                    """,
                    (
                        state.run_id,
                        checkpoint.schema_version,
                        state.workflow_kind.value,
                        state.plan_hash,
                        checkpoint.corpus_hash,
                        checkpoint.small_model_digest,
                        checkpoint.large_model_digest,
                        checkpoint.residency_regime.value,
                        state.routing_strategy.value if state.routing_strategy else None,
                        state.fixed_model_tier.value if state.fixed_model_tier else None,
                        (
                            checkpoint.cached_request_tier.value
                            if checkpoint.cached_request_tier
                            else None
                        ),
                        checkpoint.pending_escalation_category,
                        state.lifecycle_state.value,
                        state.terminal_outcome.value if state.terminal_outcome else None,
                        state.terminal_reason,
                        checkpoint.prior_elapsed_ns,
                        state.total_routing_wall_ns,
                        state.total_escalations,
                        checkpoint.total_attempts_used,
                        checkpoint.step_budget,
                        checkpoint.attempt_budget,
                        checkpoint.escalation_budget,
                        workflow_input_json,
                        execution_order_json,
                        state_json,
                        digest,
                        now_utc,
                    ),
                )

                for order_idx, (step_id, rec) in enumerate(state.step_states.items()):
                    final_out_json = (
                        _canonical_json(rec.final_output.model_dump(mode="json"))
                        if rec.final_output is not None
                        else None
                    )
                    conn.execute(
                        """
                        INSERT INTO workflow_steps (
                            run_id, step_id, step_order, step_kind, state,
                            attempt_count, final_output_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(run_id, step_id) DO UPDATE SET
                            step_order = excluded.step_order,
                            state = excluded.state,
                            attempt_count = excluded.attempt_count,
                            final_output_json = excluded.final_output_json
                        """,
                        (
                            state.run_id,
                            step_id,
                            order_idx,
                            rec.step_kind.value,
                            rec.state.value,
                            len(rec.attempts),
                            final_out_json,
                        ),
                    )
                    for att in rec.attempts:
                        rd_json = (
                            _canonical_json(att.routing_decision.model_dump(mode="json"))
                            if att.routing_decision is not None
                            else None
                        )
                        cs_json = (
                            _canonical_json(att.cost_summary)
                            if att.cost_summary is not None
                            else None
                        )
                        err_json = (
                            _canonical_json(att.error.model_dump(mode="json"))
                            if att.error is not None
                            else None
                        )
                        val_int = (
                            None
                            if att.validator_passed is None
                            else (1 if att.validator_passed else 0)
                        )
                        conn.execute(
                            """
                            INSERT INTO workflow_step_attempts (
                                run_id, step_id, attempt_number, final_state, executor_kind,
                                model_tag, routing_decision_json, cost_summary_json,
                                validator_passed, validator_message, error_json,
                                duration_ns, attempt_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(run_id, step_id, attempt_number) DO UPDATE SET
                                final_state = excluded.final_state,
                                routing_decision_json = excluded.routing_decision_json,
                                cost_summary_json = excluded.cost_summary_json,
                                validator_passed = excluded.validator_passed,
                                validator_message = excluded.validator_message,
                                error_json = excluded.error_json,
                                duration_ns = excluded.duration_ns,
                                attempt_json = excluded.attempt_json
                            """,
                            (
                                state.run_id,
                                step_id,
                                att.attempt_number,
                                att.final_state.value,
                                att.executor_kind,
                                att.model_tag,
                                rd_json,
                                cs_json,
                                val_int,
                                att.validator_message,
                                err_json,
                                att.duration_ns,
                                _canonical_json(att.model_dump(mode="json")),
                            ),
                        )

                if after_write_before_commit is not None:
                    after_write_before_commit()
                conn.execute("COMMIT")
                return True
            except Exception as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if isinstance(exc, CheckpointError):
                    raise
                if isinstance(exc, sqlite3.DatabaseError):
                    raise CheckpointCorruptionError(f"Checkpoint write failed: {exc}") from exc
                raise

    def _validate_monotonic_overwrite(
        self,
        conn: sqlite3.Connection,
        existing: sqlite3.Row,
        new_ckpt: WorkflowCheckpoint,
    ) -> None:
        state = new_ckpt.state
        if existing["lifecycle_state"] == WorkflowLifecycleState.COMPLETED.value:
            raise CheckpointIntegrityError(
                f"Cannot modify COMPLETED checkpoint for run '{state.run_id}'."
            )
        checks = (
            ("workflow_kind", state.workflow_kind.value, existing["workflow_kind"]),
            ("plan_hash", state.plan_hash, existing["plan_hash"]),
            ("corpus_hash", new_ckpt.corpus_hash, existing["corpus_hash"]),
            ("small_model_digest", new_ckpt.small_model_digest, existing["small_model_digest"]),
            ("large_model_digest", new_ckpt.large_model_digest, existing["large_model_digest"]),
            ("residency_regime", new_ckpt.residency_regime.value, existing["residency_regime"]),
            (
                "routing_strategy",
                state.routing_strategy.value if state.routing_strategy else None,
                existing["routing_strategy"],
            ),
            (
                "fixed_model_tier",
                state.fixed_model_tier.value if state.fixed_model_tier else None,
                existing["fixed_model_tier"],
            ),
        )
        for label, cur_val, old_val in checks:
            if cur_val != old_val:
                raise CheckpointIntegrityError(
                    f"Checkpoint overwrite changed immutable {label}: {old_val!r} -> {cur_val!r}"
                )
        if existing["cached_request_tier"] is not None and (
            new_ckpt.cached_request_tier is None
            or new_ckpt.cached_request_tier.value != existing["cached_request_tier"]
        ):
            raise CheckpointIntegrityError(
                "Cannot overwrite committed Strategy F cached_request_tier."
            )
        if new_ckpt.total_attempts_used < int(existing["total_attempts_used"]):
            raise CheckpointIntegrityError("Cannot decrease total_attempts_used on checkpoint.")
        if state.total_escalations < int(existing["total_escalations"]):
            raise CheckpointIntegrityError("Cannot decrease total_escalations on checkpoint.")
        if new_ckpt.prior_elapsed_ns < int(existing["prior_elapsed_ns"]):
            raise CheckpointIntegrityError("Cannot decrease prior_elapsed_ns on checkpoint.")

        prev_steps = conn.execute(
            "SELECT step_id, state, final_output_json FROM workflow_steps WHERE run_id = ?",
            (state.run_id,),
        ).fetchall()
        for row in prev_steps:
            sid = str(row["step_id"])
            cur_rec = state.step_states.get(sid)
            if cur_rec is None:
                raise CheckpointIntegrityError(f"Overwrite dropped committed step '{sid}'.")
            if row["state"] in (
                StepLifecycleState.SUCCEEDED.value,
                StepLifecycleState.FAILED.value,
            ):
                cur_out = (
                    _canonical_json(cur_rec.final_output.model_dump(mode="json"))
                    if cur_rec.final_output is not None
                    else None
                )
                if cur_rec.state.value != row["state"] or cur_out != row["final_output_json"]:
                    raise CheckpointIntegrityError(
                        f"Cannot mutate terminal step '{sid}' ({row['state']}) on checkpoint."
                    )

    def load_checkpoint(
        self,
        run_id: str,
        *,
        expected_workflow: WorkflowDefinition | None = None,
        expected_input: WorkflowInput | None = None,
        expected_config: SwitchboardConfig | None = None,
        expected_corpus_hash: str | None = None,
        expected_strategy: RoutingStrategyId | None = None,
        expected_fixed_tier: ModelTier | None = None,
    ) -> WorkflowCheckpoint:
        """Load and strictly verify integrity, schema version, and caller identity match."""
        with closing(self._connect()) as conn:
            self._verify_schema_live(conn)
            try:
                row = conn.execute(
                    "SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)
                ).fetchone()
            except sqlite3.DatabaseError as exc:
                raise CheckpointCorruptionError(f"Failed reading checkpoint: {exc}") from exc
            if row is None:
                raise CheckpointNotFoundError(f"No checkpoint found for run_id={run_id!r}.")
            if row["schema_version"] != CHECKPOINT_SCHEMA_VERSION:
                raise CheckpointCompatibilityError(
                    f"Unsupported checkpoint schema version {row['schema_version']!r}"
                )

            try:
                wf_in = WorkflowInput.model_validate_json(row["workflow_input_json"])
                state = WorkflowExecutionState.model_validate_json(row["state_json"])
                execution_order = tuple(json.loads(row["execution_order_json"]))
                if execution_order != state.execution_order:
                    raise CheckpointCorruptionError(
                        "execution_order_json diverges from serialized state."
                    )
                step_rows = conn.execute(
                    "SELECT * FROM workflow_steps WHERE run_id = ? ORDER BY step_order ASC",
                    (run_id,),
                ).fetchall()
                attempt_rows = conn.execute(
                    """
                    SELECT * FROM workflow_step_attempts
                    WHERE run_id = ?
                    ORDER BY step_id ASC, attempt_number ASC
                    """,
                    (run_id,),
                ).fetchall()
            except CheckpointError:
                raise
            except (
                sqlite3.DatabaseError,
                json.JSONDecodeError,
                ValidationError,
                ValueError,
            ) as exc:
                raise CheckpointCorruptionError(
                    f"Corrupted checkpoint payload for run '{run_id}': {exc}"
                ) from exc

            # Cross-verify normalized step and attempt tables against state_json.
            if len(step_rows) != len(state.step_states):
                raise CheckpointCorruptionError(
                    f"Step row count ({len(step_rows)}) != state step count "
                    f"({len(state.step_states)})."
                )
            attempts_by_step: dict[str, list[StepAttemptRecord]] = {}
            for att_row in attempt_rows:
                try:
                    parsed_att = StepAttemptRecord.model_validate_json(att_row["attempt_json"])
                except (ValidationError, ValueError) as exc:
                    raise CheckpointCorruptionError(
                        f"Corrupted attempt row for '{run_id}': {exc}"
                    ) from exc
                if (
                    str(att_row["step_id"]) not in state.step_states
                    or parsed_att.attempt_number != int(att_row["attempt_number"])
                    or parsed_att.final_state.value != str(att_row["final_state"])
                ):
                    raise CheckpointCorruptionError(
                        f"Normalized attempt metadata mismatch for step '{att_row['step_id']}'."
                    )
                attempts_by_step.setdefault(str(att_row["step_id"]), []).append(parsed_att)

            for srow in step_rows:
                sid = str(srow["step_id"])
                rec = state.step_states.get(sid)
                if rec is None:
                    raise CheckpointCorruptionError(f"Unknown normalized step row '{sid}'.")
                table_atts = tuple(attempts_by_step.get(sid, ()))
                if (
                    rec.step_kind.value != str(srow["step_kind"])
                    or rec.state.value != str(srow["state"])
                    or len(rec.attempts) != int(srow["attempt_count"])
                    or rec.attempts != table_atts
                ):
                    raise CheckpointCorruptionError(f"Normalized step record mismatch for '{sid}'.")
                expected_out = (
                    _canonical_json(rec.final_output.model_dump(mode="json"))
                    if rec.final_output is not None
                    else None
                )
                if expected_out != srow["final_output_json"]:
                    raise CheckpointCorruptionError(
                        f"Normalized final_output mismatch for step '{sid}'."
                    )

            try:
                ckpt = WorkflowCheckpoint(
                    schema_version=str(row["schema_version"]),
                    workflow_input=wf_in,
                    state=state,
                    corpus_hash=row["corpus_hash"],
                    small_model_digest=str(row["small_model_digest"]),
                    large_model_digest=str(row["large_model_digest"]),
                    residency_regime=ResidencyRegime(str(row["residency_regime"])),
                    cached_request_tier=(
                        ModelTier(str(row["cached_request_tier"]))
                        if row["cached_request_tier"] is not None
                        else None
                    ),
                    pending_escalation_category=row["pending_escalation_category"],
                    prior_elapsed_ns=int(row["prior_elapsed_ns"]),
                    total_attempts_used=int(row["total_attempts_used"]),
                    step_budget=int(row["step_budget"]),
                    attempt_budget=int(row["attempt_budget"]),
                    escalation_budget=int(row["escalation_budget"]),
                )
            except (ValidationError, ValueError) as exc:
                raise CheckpointCorruptionError(
                    f"Checkpoint structural validation failed: {exc}"
                ) from exc

            if not hmac.compare_digest(ckpt.digest_hex(), str(row["state_sha256"])):
                raise CheckpointCorruptionError(
                    f"Checkpoint integrity SHA-256 mismatch for run '{run_id}'."
                )

            if (
                state.workflow_kind.value != str(row["workflow_kind"])
                or state.plan_hash != str(row["plan_hash"])
                or state.total_routing_wall_ns != int(row["total_routing_wall_ns"])
                or state.total_escalations != int(row["total_escalations"])
                or state.lifecycle_state.value != str(row["lifecycle_state"])
                or (state.routing_strategy.value if state.routing_strategy else None)
                != row["routing_strategy"]
                or (state.fixed_model_tier.value if state.fixed_model_tier else None)
                != row["fixed_model_tier"]
                or (state.terminal_outcome.value if state.terminal_outcome else None)
                != row["terminal_outcome"]
                or state.terminal_reason != row["terminal_reason"]
            ):
                raise CheckpointCorruptionError(
                    f"Checkpoint summary columns diverge from state for run '{run_id}'."
                )

        self._verify_expected_identity(
            ckpt,
            expected_workflow=expected_workflow,
            expected_input=expected_input,
            expected_config=expected_config,
            expected_corpus_hash=expected_corpus_hash,
            expected_strategy=expected_strategy,
            expected_fixed_tier=expected_fixed_tier,
        )
        return ckpt

    def _verify_expected_identity(
        self,
        ckpt: WorkflowCheckpoint,
        *,
        expected_workflow: WorkflowDefinition | None,
        expected_input: WorkflowInput | None,
        expected_config: SwitchboardConfig | None,
        expected_corpus_hash: str | None,
        expected_strategy: RoutingStrategyId | None,
        expected_fixed_tier: ModelTier | None,
    ) -> None:
        state = ckpt.state
        if expected_workflow is not None:
            if expected_workflow.workflow_kind != state.workflow_kind:
                raise CheckpointMismatchError(
                    f"Workflow kind mismatch: checkpoint={state.workflow_kind.value}, "
                    f"expected={expected_workflow.workflow_kind.value}"
                )
            expected_hash = expected_workflow.canonical_plan_hash()
            if expected_hash != state.plan_hash:
                raise CheckpointMismatchError(
                    f"Plan hash mismatch: checkpoint={state.plan_hash}, expected={expected_hash}"
                )
        if expected_config is not None:
            if expected_config.small_model.digest != ckpt.small_model_digest:
                raise CheckpointMismatchError("small_model digest mismatch against checkpoint.")
            if expected_config.large_model.digest != ckpt.large_model_digest:
                raise CheckpointMismatchError("large_model digest mismatch against checkpoint.")
            if expected_config.residency_regime != ckpt.residency_regime:
                raise CheckpointMismatchError("residency_regime mismatch against checkpoint.")
        if (
            expected_corpus_hash is not None
            and ckpt.corpus_hash is not None
            and expected_corpus_hash.lower() != ckpt.corpus_hash
        ):
            raise CheckpointMismatchError("corpus_hash mismatch against checkpoint.")
        if expected_corpus_hash is not None and ckpt.corpus_hash is None:
            raise CheckpointMismatchError("Checkpoint lacks required corpus_hash binding.")
        if expected_strategy != state.routing_strategy and (
            expected_strategy is not None or expected_input is not None
        ):
            raise CheckpointMismatchError(
                f"routing_strategy mismatch: checkpoint={state.routing_strategy}, "
                f"expected={expected_strategy}"
            )
        if expected_fixed_tier != state.fixed_model_tier and (
            expected_fixed_tier is not None or expected_input is not None
        ):
            raise CheckpointMismatchError(
                f"fixed_model_tier mismatch: checkpoint={state.fixed_model_tier}, "
                f"expected={expected_fixed_tier}"
            )
        if expected_input is not None:
            orig = ckpt.workflow_input
            mismatches = [
                field
                for field in (
                    "query",
                    "policy_allowed",
                    "refusal_reason",
                    "max_total_steps",
                    "max_total_attempts",
                    "max_escalations",
                    "max_total_latency_ms",
                    "reserved_latency_ms",
                )
                if getattr(orig, field) != getattr(expected_input, field)
            ]
            if mismatches:
                raise CheckpointMismatchError(
                    f"Resume workflow_input conflicts with checkpoint on: {mismatches}"
                )


__all__ = [
    "CHECKPOINT_SCHEMA_VERSION",
    "CheckpointCompatibilityError",
    "CheckpointConcurrencyError",
    "CheckpointCorruptionError",
    "CheckpointError",
    "CheckpointIntegrityError",
    "CheckpointMismatchError",
    "CheckpointNotFoundError",
    "CheckpointSecurityError",
    "SQLiteCheckpointStore",
    "WorkflowCheckpoint",
]
