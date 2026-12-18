# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""SQLite-backed capability grant broker with durable replay limits.

This is a policy evaluator and audit journal. It does not execute tools or
replace native operating-system permission enforcement.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .momo_runtime import (
    Approval,
    AuthorizationDecision,
    CapabilityGrant,
    Risk,
    ToolRequest,
)


class PersistentPermissionBroker:
    """Persist grants, revocation, usage counters and authorization decisions."""

    SCHEMA_VERSION = 2
    APPROVAL_MODES = {"per_call", "standing_scoped", "never_allowed"}

    def __init__(self, database: str | Path = "/var/lib/momo/permissions.sqlite3"):
        self.database = Path(database)
        self.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._initialize()
        try:
            os.chmod(self.database, 0o600)
        except OSError:
            # Some managed/read-only filesystems do not permit chmod.
            pass

    def _connect(self):
        connection = sqlite3.connect(str(self.database), timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def _initialize(self):
        with self._connect() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > self.SCHEMA_VERSION:
                raise RuntimeError("Permission database schema is newer than this runtime")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS capability_grants (
                    grant_id TEXT PRIMARY KEY,
                    subject TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    risk TEXT NOT NULL CHECK(risk IN ('R0','R1','R2','R3','R4')),
                    expires_at TEXT NOT NULL,
                    approval_mode TEXT NOT NULL,
                    max_uses INTEGER NOT NULL CHECK(max_uses >= 1),
                    uses INTEGER NOT NULL DEFAULT 0 CHECK(uses >= 0),
                    revoked INTEGER NOT NULL DEFAULT 0 CHECK(revoked IN (0,1))
                );

                CREATE TABLE IF NOT EXISTS authorization_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    at TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    risk TEXT NOT NULL,
                    allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),
                    reason TEXT NOT NULL,
                    grant_id TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_grants_scope
                    ON capability_grants(subject, action, resource, risk);
                CREATE TABLE IF NOT EXISTS grant_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    grant_id TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource TEXT NOT NULL,
                    risk TEXT NOT NULL CHECK(risk IN ('R0','R1','R2','R3','R4')),
                    reserved_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('reserved','committed','released'))
                );

                CREATE INDEX IF NOT EXISTS idx_authorization_events_time
                    ON authorization_events(event_id DESC);
                CREATE INDEX IF NOT EXISTS idx_reservations_state
                    ON grant_reservations(state, expires_at);
                """
            )
            connection.execute(f"PRAGMA user_version = {self.SCHEMA_VERSION}")

    @staticmethod
    def _validate_grant(grant: CapabilityGrant) -> None:
        for name in ("grant_id", "subject", "action", "resource"):
            if not isinstance(getattr(grant, name), str) or not getattr(grant, name).strip():
                raise ValueError(f"Grant {name} must not be empty")
        if not isinstance(grant.risk, Risk):
            raise ValueError("Grant risk must be a Risk value")
        if grant.expires_at.tzinfo is None or grant.expires_at.utcoffset() is None:
            raise ValueError("Grant expiry must be timezone-aware")
        if grant.approval_mode not in PersistentPermissionBroker.APPROVAL_MODES:
            raise ValueError("Unsupported approval mode")
        if not isinstance(grant.max_uses, int) or grant.max_uses < 1:
            raise ValueError("Grant max_uses must be a positive integer")

    @staticmethod
    def _request_fields(request: ToolRequest):
        if not isinstance(request.risk, Risk):
            raise ValueError("Request risk must be a Risk value")
        for name in ("subject", "action", "resource"):
            if not isinstance(getattr(request, name), str) or not getattr(request, name).strip():
                raise ValueError(f"Request {name} must not be empty")
        return request.subject, request.action, request.resource, request.risk.value

    def add_grant(self, grant: CapabilityGrant) -> None:
        self._validate_grant(grant)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO capability_grants(
                    grant_id, subject, action, resource, risk, expires_at,
                    approval_mode, max_uses, uses, revoked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0)
                """,
                (
                    grant.grant_id, grant.subject, grant.action, grant.resource,
                    grant.risk.value, grant.expires_at.isoformat(),
                    grant.approval_mode, grant.max_uses,
                ),
            )

    def revoke(self, grant_id: str) -> bool:
        if not isinstance(grant_id, str) or not grant_id.strip():
            raise ValueError("Grant ID must not be empty")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT subject, action, resource, risk FROM capability_grants WHERE grant_id = ?",
                (grant_id,),
            ).fetchone()
            cursor = connection.execute(
                "UPDATE capability_grants SET revoked = 1 WHERE grant_id = ? AND revoked = 0",
                (grant_id,),
            )
            changed = cursor.rowcount > 0
            if changed and row is not None:
                connection.execute(
                    """
                    INSERT INTO authorization_events(
                        at, subject, action, resource, risk, allowed, reason, grant_id
                    ) VALUES (?, ?, ?, ?, ?, 0, 'Capability grant revoked', ?)
                    """,
                    (
                        datetime.now(timezone.utc).isoformat(),
                        row["subject"], row["action"], row["resource"],
                        row["risk"], grant_id,
                    ),
                )
            connection.commit()
        return changed

    def _audit(self, connection, request, allowed, reason, grant_id=None, at=None):
        connection.execute(
            """
            INSERT INTO authorization_events(
                at, subject, action, resource, risk, allowed, reason, grant_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (at or datetime.now(timezone.utc)).isoformat(),
                request.subject, request.action, request.resource, request.risk.value,
                1 if allowed else 0, reason, grant_id,
            ),
        )

    def authorize(
        self,
        request: ToolRequest,
        approval: Approval | None = None,
        now: datetime | None = None,
    ) -> AuthorizationDecision:
        self._request_fields(request)
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None or now.utcoffset() is None:
            reason = "Authorization time must be timezone-aware"
            with self._connect() as connection:
                self._audit(connection, request, False, reason)
            return AuthorizationDecision(False, reason)

        if request.risk in {Risk.R3, Risk.R4}:
            if approval is None or not approval.approved:
                reason = "Explicit per-action approval required"
                with self._connect() as connection:
                    self._audit(connection, request, False, reason, at=now)
                return AuthorizationDecision(False, reason)
            if (
                approval.subject != request.subject
                or approval.action != request.action
                or approval.resource != request.resource
            ):
                reason = "Approval does not match this request"
                with self._connect() as connection:
                    self._audit(connection, request, False, reason, at=now)
                return AuthorizationDecision(False, reason)

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT * FROM capability_grants
                WHERE subject = ? AND action = ? AND resource = ? AND risk = ?
                  AND revoked = 0 AND uses < max_uses
                ORDER BY rowid
                """,
                self._request_fields(request),
            ).fetchall()

            for row in rows:
                if row["approval_mode"] not in self.APPROVAL_MODES:
                    continue
                if row["approval_mode"] == "never_allowed":
                    continue
                try:
                    expiry = datetime.fromisoformat(row["expires_at"])
                except ValueError:
                    continue
                if expiry.tzinfo is None or expiry.utcoffset() is None or expiry <= now:
                    continue

                updated = connection.execute(
                    """
                    UPDATE capability_grants SET uses = uses + 1
                    WHERE grant_id = ? AND uses < max_uses AND revoked = 0
                    """,
                    (row["grant_id"],),
                )
                if updated.rowcount == 1:
                    reason = "Matching active persistent capability grant"
                    self._audit(connection, request, True, reason, row["grant_id"], now)
                    connection.commit()
                    return AuthorizationDecision(True, reason, row["grant_id"])

            reason = "No active matching capability grant"
            self._audit(connection, request, False, reason, at=now)
            connection.commit()
        return AuthorizationDecision(False, reason)


    @staticmethod
    def _reservation_id(reservation_id) -> str:
        if not isinstance(reservation_id, str) or not reservation_id.strip():
            raise ValueError("A reservation needs a non-empty identifier")
        return reservation_id.strip()

    @staticmethod
    def _aware(now: datetime | None) -> datetime | None:
        if now is not None and (now.tzinfo is None or now.utcoffset() is None):
            return None
        return now

    def _open_reservation(self, connection, reservation_id: str):
        return connection.execute(
            "SELECT * FROM grant_reservations WHERE reservation_id = ?", (reservation_id,)
        ).fetchone()

    @staticmethod
    def _reservation_matches(row, fields) -> bool:
        subject, action, resource, risk = fields
        return (
            row["subject"] == subject
            and row["action"] == action
            and row["resource"] == resource
            and row["risk"] == risk
        )

    def reserve(
        self,
        request: ToolRequest,
        reservation_id: str,
        *,
        ttl_seconds: int = 300,
        now: datetime | None = None,
    ) -> AuthorizationDecision:
        """Take one grant use for a step, without deciding that the step started.

        The reservation is idempotent by identifier: a retry that carries the same
        identifier reuses the same grant use instead of spending another one, and a
        step that never starts can hand the use back with `release`.
        """
        fields = self._request_fields(request)
        reservation_id = self._reservation_id(reservation_id)
        if not isinstance(ttl_seconds, int) or ttl_seconds < 1:
            raise ValueError("A reservation needs a positive lifetime in seconds")
        at = self._aware(now)
        if at is None:
            reason = "Authorization time must be timezone-aware"
            with self._connect() as connection:
                self._audit(connection, request, False, reason)
            return AuthorizationDecision(False, reason)

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = self._open_reservation(connection, reservation_id)
            if existing is not None:
                if not self._reservation_matches(existing, fields):
                    reason = "Reservation identifier is bound to another request"
                    self._audit(connection, request, False, reason, existing["grant_id"], at)
                    connection.commit()
                    return AuthorizationDecision(False, reason)
                if existing["state"] == "committed":
                    reason = "Reservation was already committed"
                    self._audit(connection, request, False, reason, existing["grant_id"], at)
                    connection.commit()
                    return AuthorizationDecision(False, reason)
                if existing["state"] == "reserved":
                    if datetime.fromisoformat(existing["expires_at"]) <= at:
                        connection.execute(
                            "UPDATE grant_reservations SET state = 'released' "
                            "WHERE reservation_id = ?",
                            (reservation_id,),
                        )
                        connection.execute(
                            "UPDATE capability_grants SET uses = uses - 1 "
                            "WHERE grant_id = ? AND uses > 0",
                            (existing["grant_id"],),
                        )
                        reason = "Reservation expired before the step started"
                        self._audit(connection, request, False, reason, existing["grant_id"], at)
                        connection.commit()
                        return AuthorizationDecision(False, reason)
                    reason = "Existing reservation is still open for this step"
                    self._audit(connection, request, True, reason, existing["grant_id"], at)
                    connection.commit()
                    return AuthorizationDecision(True, reason, existing["grant_id"])
                # A released reservation holds no use, so it is armed again below:
                # the grant selection decides whether the broker can back it.

            rows = connection.execute(
                """
                SELECT * FROM capability_grants
                WHERE subject = ? AND action = ? AND resource = ? AND risk = ?
                  AND revoked = 0 AND uses < max_uses
                ORDER BY rowid
                """,
                fields,
            ).fetchall()
            for row in rows:
                if row["approval_mode"] not in self.APPROVAL_MODES:
                    continue
                if row["approval_mode"] == "never_allowed":
                    continue
                try:
                    expiry = datetime.fromisoformat(row["expires_at"])
                except ValueError:
                    continue
                if expiry.tzinfo is None or expiry.utcoffset() is None or expiry <= at:
                    continue
                updated = connection.execute(
                    "UPDATE capability_grants SET uses = uses + 1 "
                    "WHERE grant_id = ? AND uses < max_uses AND revoked = 0",
                    (row["grant_id"],),
                )
                if updated.rowcount != 1:
                    continue
                connection.execute(
                    """
                    INSERT INTO grant_reservations(
                        reservation_id, grant_id, subject, action, resource, risk,
                        reserved_at, expires_at, state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'reserved')
                    ON CONFLICT(reservation_id) DO UPDATE SET
                        grant_id = excluded.grant_id,
                        reserved_at = excluded.reserved_at,
                        expires_at = excluded.expires_at,
                        state = 'reserved'
                    """,
                    (
                        reservation_id, row["grant_id"], *fields,
                        at.isoformat(),
                        (at + timedelta(seconds=ttl_seconds)).isoformat(),
                    ),
                )
                reason = "Reserved a matching active capability grant"
                self._audit(connection, request, True, reason, row["grant_id"], at)
                connection.commit()
                return AuthorizationDecision(True, reason, row["grant_id"])

            reason = "No active matching capability grant"
            self._audit(connection, request, False, reason, at=at)
            connection.commit()
        return AuthorizationDecision(False, reason)

    def commit(self, reservation_id: str, now: datetime | None = None) -> bool:
        """Mark a reservation as used by a step that really started."""
        reservation_id = self._reservation_id(reservation_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._open_reservation(connection, reservation_id)
            if row is None:
                connection.commit()
                return False
            if row["state"] == "committed":
                connection.commit()
                return True
            if row["state"] != "reserved":
                connection.commit()
                return False
            connection.execute(
                "UPDATE grant_reservations SET state = 'committed' WHERE reservation_id = ?",
                (reservation_id,),
            )
            connection.commit()
        return True

    def release(self, reservation_id: str, now: datetime | None = None) -> bool:
        """Hand a reserved use back because the step did not start."""
        reservation_id = self._reservation_id(reservation_id)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = self._open_reservation(connection, reservation_id)
            if row is None:
                connection.commit()
                return False
            if row["state"] == "released":
                connection.commit()
                return True
            if row["state"] == "committed":
                connection.commit()
                return False
            connection.execute(
                "UPDATE grant_reservations SET state = 'released' WHERE reservation_id = ?",
                (reservation_id,),
            )
            connection.execute(
                "UPDATE capability_grants SET uses = uses - 1 WHERE grant_id = ? AND uses > 0",
                (row["grant_id"],),
            )
            connection.commit()
        return True

    def reservation(self, reservation_id: str) -> dict | None:
        reservation_id = self._reservation_id(reservation_id)
        with self._connect() as connection:
            row = self._open_reservation(connection, reservation_id)
            return dict(row) if row is not None else None

    def open_reservations(self, now: datetime | None = None) -> list[dict]:
        at = self._aware(now) or datetime.now(timezone.utc)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM grant_reservations WHERE state = 'reserved' AND expires_at > ? "
                "ORDER BY reserved_at",
                (at.isoformat(),),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_events(self, limit: int = 100) -> list[dict]:
        if not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("Audit event limit must be between 1 and 1000")
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT event_id, at, subject, action, resource, risk,
                       allowed, reason, grant_id
                FROM authorization_events ORDER BY event_id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
