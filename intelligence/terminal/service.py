# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""One terminal: classify the command, ask when needed, run it, log it.

The order is fixed and there is no other way in:

1. the policy reads the command and says allow, approval or refuse;
2. a refused command is logged and never reaches a shell;
3. a command that needs a yes becomes a request the person answers in the
   interface, and the service holds no method that answers it on their behalf;
4. an allowed or approved command runs in the shell under its cgroup limits;
5. every outcome is written to the local log.

The intelligence layer talks to this service like any other caller, so it can
ask for a command and cannot run one that needs a person without their answer.
"""
from __future__ import annotations

from pathlib import Path

from intelligence.execution.cgroups import (
    CgroupLimits,
    CgroupUnavailable,
    detect,
)
from intelligence.terminal.approval import ApprovalQueue, ApprovalUnknown
from intelligence.terminal.isolation import probe as probe_isolation
from intelligence.terminal.log import CommandLog
from intelligence.terminal.policy import APPROVAL, REFUSE, classify
from intelligence.terminal.session import Output, TerminalError, TerminalSession

MIB = 1024 * 1024
DEFAULT_MEMORY_BYTES = 256 * MIB
DEFAULT_PIDS = 64
DEFAULT_WORKSPACE = Path.home() / ".momo" / "terminal"
WORKSPACE_ENV = "MOMO_TERMINAL_ROOT"

# A backend was not given, so one is detected; None means there is none.
_DETECT = object()
# The same for isolation: not given means probe for it, None means there is none.
_DETECT_ISOLATION = object()


class TerminalService:
    """The terminal as the rest of the system sees it."""

    def __init__(self, workspace: Path | None = None, log: CommandLog | None = None,
                 approvals: ApprovalQueue | None = None,
                 limits: CgroupLimits | None = None, backend=_DETECT,
                 session_factory=None, require_limits: bool = True,
                 isolation=_DETECT_ISOLATION, require_isolation: bool = True) -> None:
        self.workspace = Path(workspace or _workspace_from_env()).expanduser()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.workspace = self.workspace.resolve()
        self.log = log or CommandLog()
        self.approvals = approvals or ApprovalQueue()
        self.require_limits = require_limits
        self.limits = limits or CgroupLimits(memory_max_bytes=DEFAULT_MEMORY_BYTES,
                                             pids_max=DEFAULT_PIDS)
        if backend is _DETECT:
            backend, detail = detect()
        elif backend is None:
            # Said on purpose: this service runs with no limits, and the tests
            # that pass None are proving it refuses to.
            detail = "no cgroup backend was given"
        else:
            detail = getattr(backend, "detail", "")
        self.backend = backend
        self.backend_detail = detail
        if isolation is _DETECT_ISOLATION:
            self.isolation = probe_isolation()
        else:
            self.isolation = isolation
        self.require_isolation = require_isolation
        self._session_factory = session_factory or self._make_session
        self._session: TerminalSession | None = None

    def state(self) -> dict[str, object]:
        """What the interface needs to say about this terminal, truthfully."""
        return {
            "workspace": str(self.workspace),
            "limits": {"memory_bytes": self.limits.memory_max_bytes,
                       "pids": self.limits.pids_max},
            "limits_available": self.backend is not None and not self._limits_refused(),
            "backend": getattr(self.backend, "kind", None),
            "backend_detail": self.backend_detail,
            "isolation_available": self.isolation is not None,
            "isolation": self.isolation.as_json() if self.isolation is not None else None,
            "session": "running" if self._session is not None and self._session.alive else "idle",
            "pending": [item.as_json() for item in self.approvals.pending()],
        }

    def submit(self, command: str) -> dict[str, object]:
        """Ask the terminal to run a command the person typed."""
        verdict = classify(command, self.workspace)
        if verdict.decision == REFUSE:
            self.log.record({"command": verdict.command, "decision": REFUSE,
                             "category": verdict.category, "reason": verdict.reason,
                             "ran": False})
            return {"status": "refused", "category": verdict.category, "reason": verdict.reason}
        if verdict.decision == APPROVAL:
            try:
                pending = self.approvals.request(verdict.command, verdict)
            except ApprovalUnknown as error:
                return {"status": "refused", "category": "queue_full", "reason": str(error)}
            self.log.record({"command": verdict.command, "decision": APPROVAL,
                             "category": verdict.category, "reason": verdict.reason,
                             "ran": False, "approval": pending.id})
            return {"status": "approval", "approval_id": pending.id,
                    "category": verdict.category, "reason": verdict.reason}
        return self._run(verdict.command, verdict)

    def approve(self, approval_id: str) -> dict[str, object]:
        """Run a command the person said yes to, exactly as it was requested."""
        try:
            pending = self.approvals.take(approval_id)
        except ApprovalUnknown:
            return {"status": "unknown", "reason": "that request is not waiting any more"}
        verdict = classify(pending.command, self.workspace)
        if verdict.decision == REFUSE:
            self.log.record({"command": pending.command, "decision": REFUSE,
                             "category": verdict.category, "reason": verdict.reason,
                             "ran": False, "approval": pending.id})
            return {"status": "refused", "category": verdict.category, "reason": verdict.reason}
        return self._run(pending.command, verdict, approval=pending.id)

    def deny(self, approval_id: str) -> dict[str, object]:
        """Answer no, and let the command go."""
        try:
            pending = self.approvals.take(approval_id)
        except ApprovalUnknown:
            return {"status": "unknown", "reason": "that request is not waiting any more"}
        self.log.record({"command": pending.command, "decision": "denied",
                         "category": pending.category, "reason": "the person said no",
                         "ran": False, "approval": pending.id})
        return {"status": "denied", "approval_id": pending.id}

    def recent(self, limit: int = 50) -> list[dict[str, object]]:
        return self.log.tail(limit)

    def close(self) -> None:
        if self._session is not None:
            self._session.close()
            self._session = None

    def _run(self, command: str, verdict, approval: str | None = None) -> dict[str, object]:
        if self.require_isolation and self.isolation is None:
            reason = ("the terminal will not run without kernel isolation: bubblewrap is "
                      "missing or its walls did not hold in the probe")
            self.log.record({"command": command, "decision": verdict.decision,
                             "category": "no_isolation", "reason": reason, "ran": False})
            return {"status": "unavailable", "reason": reason}
        if self.require_limits and self._limits_refused():
            reason = ("the terminal will not run without enforced limits: "
                      + (self.backend_detail or "no cgroup backend is available on this host"))
            self.log.record({"command": command, "decision": verdict.decision,
                             "category": "no_limits", "reason": reason, "ran": False})
            return {"status": "unavailable", "reason": reason}
        try:
            output: Output = self._session_for().run(command)
        except TerminalError as error:
            self.log.record({"command": command, "decision": verdict.decision,
                             "category": "error", "reason": str(error), "ran": False})
            return {"status": "error", "reason": str(error)}
        entry = {"command": command, "decision": verdict.decision,
                 "category": verdict.category, "ran": True,
                 "exit_code": output.exit_code, "timed_out": output.timed_out,
                 "truncated": output.truncated, "duration_ms": output.duration_ms,
                 "output_bytes": len(output.text.encode("utf-8", "surrogateescape"))}
        if approval:
            entry["approval"] = approval
        self.log.record(entry)
        result: dict[str, object] = {"status": "ran"}
        result.update(output.as_json())
        return result

    def _session_for(self) -> TerminalSession:
        if self._session is not None and self._session.alive:
            return self._session
        if self._session is not None:
            self._session.close()
        self._session = self._session_factory()
        return self._session

    def _limits_refused(self) -> bool:
        """No backend, or one that cannot carry the shell, means no limits."""
        return getattr(self.backend, "kind", "") not in {"direct", "systemd"}

    def _make_session(self) -> TerminalSession:
        backend = self.backend if getattr(self.backend, "kind", "") == "direct" else None
        return TerminalSession(self.workspace, limits=self.limits, backend=backend,
                               isolation=self.isolation)


def _workspace_from_env() -> Path:
    import os

    return Path(os.environ.get(WORKSPACE_ENV, "") or DEFAULT_WORKSPACE)


def default_service() -> TerminalService:
    """A service with the limits this host can actually enforce."""
    try:
        backend, _detail = detect()
    except CgroupUnavailable:
        backend = None
    return TerminalService(backend=backend)


__all__ = ["DEFAULT_MEMORY_BYTES", "DEFAULT_PIDS", "DEFAULT_WORKSPACE", "TerminalService",
           "WORKSPACE_ENV", "default_service"]
