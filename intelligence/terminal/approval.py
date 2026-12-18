# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Commands that wait for the person's yes.

An approval is created here and can only be answered from the interface. The
intelligence layer can ask and cannot answer: nothing in this module grants a
yes, and the terminal runs an approved command from the stored request rather
than from whatever the caller passes in at approval time.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass

TTL_SECONDS = 600
MAX_PENDING = 20


class ApprovalUnknown(KeyError):
    """Raised when an approval id names nothing that is waiting."""


@dataclass(frozen=True)
class Pending:
    """One command waiting for a decision."""

    id: str
    command: str
    category: str
    reason: str
    requested_at: float
    expires_at: float

    def as_json(self) -> dict[str, object]:
        return {"id": self.id, "command": self.command, "category": self.category,
                "reason": self.reason, "requested_at": int(self.requested_at),
                "expires_at": int(self.expires_at)}


class ApprovalQueue:
    """Waiting commands, bounded and short lived."""

    def __init__(self, ttl_seconds: float = TTL_SECONDS, max_pending: int = MAX_PENDING,
                 clock=time.time) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_pending = max_pending
        self._clock = clock
        self._pending: list[Pending] = []

    def request(self, command: str, verdict) -> Pending:
        """Record a command that needs a yes, and return the request."""
        now = self._clock()
        self._expire(now)
        if len(self._pending) >= self.max_pending:
            raise ApprovalUnknown("too many commands are already waiting for an answer")
        pending = Pending(id=f"appr-{secrets.token_hex(8)}", command=command,
                          category=getattr(verdict, "category", ""),
                          reason=getattr(verdict, "reason", ""),
                          requested_at=now, expires_at=now + self.ttl_seconds)
        self._pending.append(pending)
        return pending

    def pending(self) -> list[Pending]:
        self._expire(self._clock())
        return list(self._pending)

    def take(self, approval_id: str) -> Pending:
        """Remove and return a request; the caller then runs its stored command."""
        self._expire(self._clock())
        for position, pending in enumerate(self._pending):
            if pending.id == approval_id:
                return self._pending.pop(position)
        raise ApprovalUnknown(approval_id)

    def _expire(self, now: float) -> None:
        self._pending = [item for item in self._pending if item.expires_at > now]


__all__ = ["ApprovalQueue", "ApprovalUnknown", "MAX_PENDING", "Pending", "TTL_SECONDS"]
