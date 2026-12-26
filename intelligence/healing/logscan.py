# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Diagnosis from the service's real log, not from a guess.

The scanner reads the tail of the service's own log file, matches it against a
small table of known failure signatures, and returns the cause together with the
log lines that prove it. A signature that has no allowlisted repair is reported
as not repairable, so the loop escalates instead of inventing a fix. Anything
that looks like a credential is masked before a line can reach the journal.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .models import Diagnosis, ServiceSpec

_SECRET = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization)\s*[=:]\s*\S+",
)
MAX_TAIL_LINES = 200
MAX_EVIDENCE_LINES = 3


@dataclass(frozen=True)
class Signature:
    name: str
    cause: str
    patterns: tuple[str, ...]
    repair: tuple[str, ...] = ()
    repairable: bool = False
    notes: str = ""


SIGNATURES: tuple[Signature, ...] = (
    Signature(
        name="state.corrupt_config",
        cause="the service could not read its own state file; the bytes on disk are not valid",
        patterns=(r"JSONDecodeError", r"Expecting value", r"Expecting property name"),
        repair=("svc.state.restore", "svc.restart"),
        repairable=True,
        notes="restore the service's own backup copy, then start it again",
    ),
    Signature(
        name="process.not_running",
        cause="the service process is not running and its log ends without a clean stop",
        patterns=(r"--- supervisor start", r"Killed", r"Segmentation fault"),
        repair=("svc.restart",),
        repairable=True,
        notes="restart the registered service command",
    ),
    Signature(
        name="net.port_in_use",
        cause="another process already holds the port the service binds",
        patterns=(r"Address already in use", r"Errno 98"),
        repair=(),
        repairable=False,
        notes="reclaiming a port means signalling a process the loop cannot prove it owns",
    ),
    Signature(
        name="disk.full",
        cause="the filesystem holding the service state is full",
        patterns=(r"No space left on device", r"Errno 28"),
        repair=(),
        repairable=False,
        notes="freeing space is outside the repair scope",
    ),
    Signature(
        name="perm.denied",
        cause="the service was refused access to a file or directory",
        patterns=(r"Permission denied", r"Errno 13"),
        repair=(),
        repairable=False,
        notes="changing ownership or permissions is outside the repair scope",
    ),
)

UNKNOWN = Signature(
    name="unknown",
    cause="no known signature matched the service log",
    patterns=(),
    repair=(),
    repairable=False,
    notes="the loop does not guess: an unmatched log escalates",
)


def _mask(line: str) -> str:
    return _SECRET.sub(lambda match: f"{match.group(1)}=***", line)


def tail(spec: ServiceSpec, lines: int = MAX_TAIL_LINES) -> tuple[str, ...]:
    """The last ``lines`` lines of the service's own log, masked."""
    try:
        with open(spec.log_path, encoding="utf-8", errors="replace") as handle:
            collected = handle.readlines()[-lines:]
    except OSError:
        return ()
    return tuple(_mask(item.rstrip("\n")) for item in collected if item.strip())


def diagnose(spec: ServiceSpec, log_lines: tuple[str, ...] | None = None) -> Diagnosis:
    lines = tail(spec) if log_lines is None else log_lines
    if not lines:
        return Diagnosis("unknown", "the service has no log to read", (), (), False, UNKNOWN.notes)
    for signature in SIGNATURES:
        hits = tuple(
            line for line in lines
            if any(re.search(pattern, line) for pattern in signature.patterns)
        )
        if hits:
            evidence = tuple(hits[-MAX_EVIDENCE_LINES:])
            return Diagnosis(
                signature.name,
                signature.cause,
                evidence,
                signature.repair,
                signature.repairable,
                signature.notes,
            )
    return Diagnosis(UNKNOWN.name, UNKNOWN.cause, tuple(lines[-MAX_EVIDENCE_LINES:]), (), False, UNKNOWN.notes)


def log_size(spec: ServiceSpec) -> int:
    try:
        return Path(spec.log_path).stat().st_size
    except OSError:
        return 0
