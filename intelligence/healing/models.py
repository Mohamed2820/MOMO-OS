# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Data model for the self-healing loop.

A heal attempt is a short, ordered list of operations on ONE registered
service. Every executed operation carries its own inverse, captured before the
operation runs, so the attempt can be rolled back to the exact state it started
from. Nothing in this module executes anything; it only describes.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import Enum

SERVICE_ID = re.compile(r"[a-z][a-z0-9-]{2,31}")
_FORBIDDEN_IN_ARGUMENT = re.compile(r"[\x00-\x1f\x7f;|&$`<>]")
_ABSOLUTE = re.compile(r"^(/|~)")


class HealingError(ValueError):
    """Raised when a service definition or a heal step is not admissible."""


class Outcome(str, Enum):
    HEALTHY = "healthy"          # nothing to do, the service already answered
    HEALED = "healed"            # repaired and the probe answers again
    REFUSED = "refused"          # out of scope, nothing was executed
    ESCALATED = "escalated"      # diagnosed but no allowlisted repair exists
    FAILED = "failed"            # executed, the service is still unhealthy
    UNDONE = "undone"            # rolled back to the recorded prior state


class ReversalKind(str, Enum):
    FILE_RESTORE = "file_restore"    # put a file's exact prior bytes back
    PROCESS_STATE = "process_state"  # put a service back to running/stopped
    PACKAGE_REMOVE = "package_remove"  # uninstall what this step installed


def _digest(document: object) -> str:
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ServiceSpec:
    """One service the loop is allowed to observe and repair.

    ``argv`` is the only way this service is ever started: a caller can never
    supply a command, so there is no path from a diagnosis to an arbitrary
    process. Every path is absolute and must sit inside ``state_dir``.
    """

    service_id: str
    state_dir: str
    log_path: str
    pid_file: str
    argv: tuple[str, ...]
    config_path: str | None = None
    backup_path: str | None = None
    health_url: str | None = None

    def __post_init__(self) -> None:
        if not SERVICE_ID.fullmatch(self.service_id):
            raise HealingError(f"invalid service id: {self.service_id!r}")
        if not self.argv:
            raise HealingError("a service needs an argv")
        for item in self.argv:
            if not isinstance(item, str) or not item or _FORBIDDEN_IN_ARGUMENT.search(item):
                raise HealingError(f"argv item is not a plain argument: {item!r}")
        for path in self.paths():
            if not path.startswith("/"):
                raise HealingError(f"path must be absolute: {path!r}")
            if ".." in path.split("/"):
                raise HealingError(f"path must not contain '..': {path!r}")
        if not self.state_dir.rstrip("/"):
            raise HealingError("state_dir is required")
        if self.health_url is not None and not self.health_url.startswith(("http://127.0.0.1", "https://127.0.0.1", "http://localhost")):
            raise HealingError("health_url must be loopback")

    def paths(self) -> tuple[str, ...]:
        candidates = [self.state_dir, self.log_path, self.pid_file, self.config_path, self.backup_path]
        return tuple(item for item in candidates if item)

    def contains(self, path: str) -> bool:
        """True when ``path`` really is inside this service's state directory."""
        root = self.state_dir.rstrip("/") + "/"
        return path.startswith(root) and ".." not in path.split("/")


@dataclass(frozen=True)
class HealthStatus:
    healthy: bool
    detail: str
    checked_at: str
    evidence: tuple[str, ...] = ()

    def document(self) -> dict:
        return {"healthy": self.healthy, "detail": self.detail, "evidence": list(self.evidence)}


@dataclass(frozen=True)
class Diagnosis:
    signature: str
    cause: str
    evidence: tuple[str, ...]
    repair: tuple[str, ...] = ()      # operation ids, in order
    repairable: bool = False
    notes: str = ""

    def document(self) -> dict:
        return {
            "signature": self.signature,
            "cause": self.cause,
            "evidence": list(self.evidence),
            "repair": list(self.repair),
            "repairable": self.repairable,
        }


@dataclass(frozen=True)
class FixStep:
    operation_id: str
    arguments: dict[str, object] = field(default_factory=dict)
    description: str = ""


@dataclass(frozen=True)
class Reversal:
    """The inverse of one executed operation, captured before it ran."""

    kind: ReversalKind
    description: str
    payload: dict[str, object]

    def document(self) -> dict:
        return {"kind": self.kind.value, "description": self.description, "payload": self.payload}

    @property
    def digest(self) -> str:
        return _digest(self.document())


@dataclass(frozen=True)
class ExecutedStep:
    heal_id: str
    step_id: str
    operation_id: str
    arguments_digest: str
    reversal: Reversal
    before_hash: str
    after_hash: str
    executed_at: str
    detail: str = ""


@dataclass(frozen=True)
class HealRecord:
    heal_id: str
    service_id: str
    task_id: str | None
    outcome: Outcome
    before: HealthStatus
    diagnosis: Diagnosis | None
    steps: tuple[ExecutedStep, ...]
    after: HealthStatus | None
    before_state_hash: str
    after_state_hash: str
    created_at: str
    refusal: str = ""

    @property
    def reversible(self) -> bool:
        return bool(self.steps)


def state_hash(document: dict) -> str:
    """Canonical hash of a service's observable state, used to prove an undo."""
    return _digest(document)
