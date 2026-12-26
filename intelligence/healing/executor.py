# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The narrow dispatcher: runs one validated operation and captures its inverse.

Dispatch happens only for a call the scope guard already canonicalised, and the
inverse is captured from the real state immediately before the operation runs —
the file's exact bytes, whether the process was up — never from what the
operation intended to do. The same module applies those inverses for ``undo``.
"""
from __future__ import annotations

import base64
import hashlib
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from intelligence.execution.operations import OperationCall

from .models import HealingError, Reversal, ReversalKind, ServiceSpec, state_hash
from .probes import ServiceProbe
from .supervisor import ProcessSupervisor

MAX_RESTORED_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class ExecutionResult:
    detail: str
    reversal: Reversal
    before_hash: str
    after_hash: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _file_digest(path: str | None) -> str | None:
    if not path:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


class HealingExecutor:
    def __init__(self, supervisor: ProcessSupervisor | None = None, probe: ServiceProbe | None = None) -> None:
        self.supervisor = supervisor or ProcessSupervisor()
        self.probe = probe or ServiceProbe(self.supervisor)

    # ---- state -------------------------------------------------------
    def snapshot(self, spec: ServiceSpec) -> dict:
        status = self.supervisor.status(spec)
        return {
            "service": spec.service_id,
            "running": status.running,
            "files": {
                name: _file_digest(path)
                for name, path in (("config", spec.config_path), ("backup", spec.backup_path))
                if path
            },
        }

    def state_hash(self, spec: ServiceSpec) -> str:
        return state_hash(self.snapshot(spec))

    # ---- dispatch ----------------------------------------------------
    def execute(self, call: OperationCall, spec: ServiceSpec) -> ExecutionResult:
        before_state = self.snapshot(spec)
        before = state_hash(before_state)
        operation = call.operation_id

        if operation == "svc.status":
            health = self.probe.check(spec)
            detail = f"observed {health.detail}"
            reversal = Reversal(
                ReversalKind.PROCESS_STATE,
                "observation only: nothing to put back",
                {"service": spec.service_id, "was_running": before_state["running"], "noop": True},
            )
        elif operation in {"svc.restart", "svc.start", "svc.stop"}:
            was_running = before_state["running"]
            if operation == "svc.restart":
                pid = self.supervisor.restart(spec)
                detail = f"restarted {spec.service_id} as pid {pid}"
                self._wait_ready(spec)
            elif operation == "svc.start":
                pid = self.supervisor.start(spec)
                detail = f"started {spec.service_id} as pid {pid}"
                self._wait_ready(spec)
            else:
                self.supervisor.stop(spec)
                detail = f"stopped {spec.service_id}"
            reversal = Reversal(
                ReversalKind.PROCESS_STATE,
                f"return {spec.service_id} to {'running' if was_running else 'stopped'}",
                {"service": spec.service_id, "was_running": was_running},
            )
        elif operation == "svc.state.restore":
            detail, reversal = self._restore_state(spec)
        else:
            raise HealingError(f"operation {operation} has no dispatcher")

        return ExecutionResult(
            detail=detail,
            reversal=reversal,
            before_hash=before,
            after_hash=self.state_hash(spec),
        )

    def _wait_ready(self, spec: ServiceSpec, timeout: float = 10.0) -> bool:
        """A started process is not a healthy service: wait for its own answer."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.probe.check(spec).healthy:
                return True
            time.sleep(0.1)
        return self.probe.check(spec).healthy

    def _restore_state(self, spec: ServiceSpec) -> tuple[str, Reversal]:
        if not spec.config_path or not spec.backup_path:
            raise HealingError("this service has no config/backup pair to restore")
        if not spec.contains(spec.config_path) or not spec.contains(spec.backup_path):
            raise HealingError("config and backup must live inside the service state directory")
        prior = b""
        existed = True
        try:
            prior = Path(spec.config_path).read_bytes()
        except FileNotFoundError:
            existed = False
        except OSError as error:
            raise HealingError(f"could not read the current state file: {error}") from error
        try:
            replacement = Path(spec.backup_path).read_bytes()
        except OSError as error:
            raise HealingError(f"the service has no readable backup to restore: {error}") from error
        if len(replacement) > MAX_RESTORED_BYTES:
            raise HealingError("the backup is larger than the restore limit")
        Path(spec.config_path).write_bytes(replacement)
        reversal = Reversal(
            ReversalKind.FILE_RESTORE,
            f"put the exact prior bytes of {spec.config_path} back",
            {
                "path": spec.config_path,
                "existed": existed,
                "sha256": hashlib.sha256(prior).hexdigest() if existed else None,
                "content_b64": base64.b64encode(prior).decode("ascii") if existed else "",
            },
        )
        return f"restored {spec.config_path} from {spec.backup_path}", reversal

    # ---- undo --------------------------------------------------------
    def apply_reversal(self, spec: ServiceSpec, reversal: dict) -> str:
        kind = reversal.get("kind")
        payload = reversal.get("payload") or {}
        if kind == ReversalKind.FILE_RESTORE.value:
            return self._revert_file(spec, payload)
        if kind == ReversalKind.PROCESS_STATE.value:
            return self._revert_process(spec, payload)
        if kind == ReversalKind.PACKAGE_REMOVE.value:
            raise HealingError("this build has no package manager to remove with")
        raise HealingError(f"unknown reversal kind: {kind!r}")

    def _revert_file(self, spec: ServiceSpec, payload: dict) -> str:
        path = payload.get("path")
        if not isinstance(path, str) or not spec.contains(path):
            raise HealingError("the reversal names a path outside the service state directory")
        if not payload.get("existed"):
            try:
                Path(path).unlink()
            except FileNotFoundError:
                pass
            return f"removed {path} (it did not exist before the step)"
        raw = base64.b64decode(str(payload.get("content_b64") or ""))
        expected = payload.get("sha256")
        if hashlib.sha256(raw).hexdigest() != expected:
            raise HealingError("the stored prior content does not match its own digest")
        Path(path).write_bytes(raw)
        if _file_digest(path) != expected:
            raise HealingError("the restored file does not hash to the recorded prior state")
        return f"restored the exact prior bytes of {path}"

    def _revert_process(self, spec: ServiceSpec, payload: dict) -> str:
        if payload.get("noop"):
            return f"{spec.service_id}: observation had no side effect"
        was_running = bool(payload.get("was_running"))
        status = self.supervisor.status(spec)
        if was_running and not status.running:
            self.supervisor.start(spec)
            return f"started {spec.service_id} again"
        if not was_running and status.running:
            self.supervisor.stop(spec)
            return f"stopped {spec.service_id} again"
        return f"{spec.service_id}: already {'running' if was_running else 'stopped'}"
