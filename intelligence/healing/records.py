# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Durable healing records, including the inverse of every executed step.

One row per heal attempt, one row per executed step, and the reversal captured
before that step ran. The step journal stays the authoritative record of the
step lifecycle; this store answers the different question the undo path needs:
what exactly did this attempt change, and how do we put it back. Refusals are
stored too, marked as refusals, so an out-of-scope attempt is never mistaken for
a repair.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS heal_attempts (
    heal_id TEXT PRIMARY KEY,
    service_id TEXT NOT NULL,
    task_id TEXT,
    outcome TEXT NOT NULL,
    created_at TEXT NOT NULL,
    before_state TEXT NOT NULL,
    before_hash TEXT NOT NULL,
    after_state TEXT,
    after_hash TEXT,
    diagnosis TEXT,
    refusal TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS heal_steps (
    heal_id TEXT NOT NULL REFERENCES heal_attempts(heal_id),
    step_id TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    arguments TEXT NOT NULL,
    arguments_digest TEXT NOT NULL,
    reversal TEXT NOT NULL,
    reversal_digest TEXT NOT NULL,
    before_hash TEXT NOT NULL,
    after_hash TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (heal_id, step_id)
);

CREATE TABLE IF NOT EXISTS heal_undos (
    undo_id TEXT PRIMARY KEY,
    heal_id TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    reverted_steps INTEGER NOT NULL,
    expected_hash TEXT NOT NULL,
    actual_hash TEXT NOT NULL,
    restored INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class StoredStep:
    heal_id: str
    step_id: str
    operation_id: str
    arguments: dict
    arguments_digest: str
    reversal: dict
    reversal_digest: str
    before_hash: str
    after_hash: str
    executed_at: str
    detail: str


@dataclass(frozen=True)
class StoredAttempt:
    heal_id: str
    service_id: str
    task_id: str | None
    outcome: str
    created_at: str
    sequence: int
    before_state: dict
    before_hash: str
    after_state: dict | None
    after_hash: str | None
    diagnosis: dict | None
    refusal: str
    steps: tuple[StoredStep, ...]


class HealStore:
    def __init__(self, database: str | Path) -> None:
        self.database = str(database)
        Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.database, timeout=10) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def open_attempt(self, heal_id: str, service_id: str, created_at: str, before_state: dict, before_hash: str) -> None:
        """Write the attempt row first so its steps can reference it while it runs."""
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO heal_attempts(
                    heal_id, service_id, task_id, outcome, created_at,
                    before_state, before_hash, after_state, after_hash, diagnosis, refusal
                ) VALUES (?, ?, NULL, 'pending', ?, ?, ?, NULL, NULL, NULL, '')
                ON CONFLICT(heal_id) DO NOTHING
                """,
                (heal_id, service_id, created_at, json.dumps(before_state, sort_keys=True), before_hash),
            )
            connection.commit()

    def save_attempt(self, record, before_state: dict, after_state: dict | None) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO heal_attempts(
                    heal_id, service_id, task_id, outcome, created_at,
                    before_state, before_hash, after_state, after_hash, diagnosis, refusal
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(heal_id) DO UPDATE SET
                    task_id = excluded.task_id,
                    outcome = excluded.outcome,
                    after_state = excluded.after_state,
                    after_hash = excluded.after_hash,
                    diagnosis = excluded.diagnosis,
                    refusal = excluded.refusal
                """,
                (
                    record.heal_id,
                    record.service_id,
                    record.task_id,
                    record.outcome.value,
                    record.created_at,
                    json.dumps(before_state, sort_keys=True),
                    record.before_state_hash,
                    json.dumps(after_state, sort_keys=True) if after_state is not None else None,
                    record.after_state_hash,
                    json.dumps(record.diagnosis.document(), sort_keys=True) if record.diagnosis else None,
                    record.refusal,
                ),
            )
            for step in record.steps:
                connection.execute(
                    """
                    INSERT INTO heal_steps(
                        heal_id, step_id, operation_id, arguments, arguments_digest,
                        reversal, reversal_digest, before_hash, after_hash, executed_at, detail
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(heal_id, step_id) DO UPDATE SET
                        after_hash = excluded.after_hash,
                        detail = excluded.detail
                    """,
                    (
                        step.heal_id,
                        step.step_id,
                        step.operation_id,
                        json.dumps({"digest": step.arguments_digest}, sort_keys=True),
                        step.arguments_digest,
                        json.dumps(step.reversal.document(), sort_keys=True),
                        step.reversal.digest,
                        step.before_hash,
                        step.after_hash,
                        step.executed_at,
                        step.detail,
                    ),
                )
            connection.commit()

    def save_step(self, step) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO heal_steps(
                    heal_id, step_id, operation_id, arguments, arguments_digest,
                    reversal, reversal_digest, before_hash, after_hash, executed_at, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(heal_id, step_id) DO UPDATE SET
                    after_hash = excluded.after_hash,
                    detail = excluded.detail
                """,
                (
                    step.heal_id,
                    step.step_id,
                    step.operation_id,
                    json.dumps({"digest": step.arguments_digest}, sort_keys=True),
                    step.arguments_digest,
                    json.dumps(step.reversal.document(), sort_keys=True),
                    step.reversal.digest,
                    step.before_hash,
                    step.after_hash,
                    step.executed_at,
                    step.detail,
                ),
            )
            connection.commit()

    def get(self, heal_id: str) -> StoredAttempt:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT rowid AS sequence, * FROM heal_attempts WHERE heal_id = ?", (heal_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"unknown heal id: {heal_id}")
            steps = connection.execute(
                "SELECT * FROM heal_steps WHERE heal_id = ? ORDER BY step_id", (heal_id,)
            ).fetchall()
        return StoredAttempt(
            heal_id=row["heal_id"],
            service_id=row["service_id"],
            task_id=row["task_id"],
            outcome=row["outcome"],
            created_at=row["created_at"],
            sequence=int(row["sequence"]),
            before_state=json.loads(row["before_state"]),
            before_hash=row["before_hash"],
            after_state=json.loads(row["after_state"]) if row["after_state"] else None,
            after_hash=row["after_hash"],
            diagnosis=json.loads(row["diagnosis"]) if row["diagnosis"] else None,
            refusal=row["refusal"],
            steps=tuple(
                StoredStep(
                    heal_id=item["heal_id"],
                    step_id=item["step_id"],
                    operation_id=item["operation_id"],
                    arguments=json.loads(item["arguments"]),
                    arguments_digest=item["arguments_digest"],
                    reversal=json.loads(item["reversal"]),
                    reversal_digest=item["reversal_digest"],
                    before_hash=item["before_hash"],
                    after_hash=item["after_hash"],
                    executed_at=item["executed_at"],
                    detail=item["detail"],
                )
                for item in steps
            ),
        )

    def list_attempts(self, limit: int = 50) -> tuple[StoredAttempt, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT heal_id FROM heal_attempts ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return tuple(self.get(row["heal_id"]) for row in rows)

    def record_undo(self, undo) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO heal_undos(
                    undo_id, heal_id, applied_at, reverted_steps,
                    expected_hash, actual_hash, restored
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    undo.undo_id,
                    undo.heal_id,
                    undo.applied_at,
                    undo.reverted_steps,
                    undo.expected_hash,
                    undo.actual_hash,
                    1 if undo.restored else 0,
                ),
            )
            connection.commit()

    def undos(self, heal_id: str) -> tuple[dict, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM heal_undos WHERE heal_id = ? ORDER BY applied_at", (heal_id,)
            ).fetchall()
        return tuple(dict(row) for row in rows)
