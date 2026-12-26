# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Process control for exactly one registered service.

The supervisor never takes a command from a caller. It starts the ``argv`` the
service spec already carries, records the pid in that service's pid file, and
refuses to signal a pid whose kernel-reported command line does not match the
service it claims to manage. That check is what keeps a stale or hand-edited pid
file from turning a repair into "kill something else".
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .models import ServiceSpec


@dataclass(frozen=True)
class ProcessStatus:
    running: bool
    pid: int | None
    detail: str


class ProcessSupervisor:
    def __init__(self, *, term_timeout: float = 5.0) -> None:
        self.term_timeout = term_timeout

    # ---- observation -------------------------------------------------
    @staticmethod
    def _read_pid(spec: ServiceSpec) -> int | None:
        try:
            raw = Path(spec.pid_file).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if not raw.isdigit():
            return None
        return int(raw)

    @staticmethod
    def _cmdline(pid: int) -> tuple[str, ...]:
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return ()
        return tuple(part for part in raw.split(b"\x00") if part)

    @classmethod
    def _belongs_to_service(cls, spec: ServiceSpec, pid: int) -> bool:
        """True only when the live process really is this service's command."""
        line = cls._cmdline(pid)
        if not line:
            return False
        expected = tuple(item.encode() for item in spec.argv)
        return line[: len(expected)] == expected or line[-len(expected):] == expected

    @classmethod
    def _alive(cls, pid: int) -> bool:
        """True only for a live process: a zombie has already exited."""
        try:
            state = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            state = ""
        if state:
            fields = state.rsplit(")", 1)[-1].split()
            if fields and fields[0] in {"Z", "X", "x"}:
                return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def status(self, spec: ServiceSpec) -> ProcessStatus:
        pid = self._read_pid(spec)
        if pid is None:
            return ProcessStatus(False, None, "no pid file")
        if not self._alive(pid):
            return ProcessStatus(False, pid, f"pid {pid} is not running")
        if not self._belongs_to_service(spec, pid):
            return ProcessStatus(False, pid, f"pid {pid} belongs to another command")
        return ProcessStatus(True, pid, f"pid {pid} is running")

    # ---- control -----------------------------------------------------
    def start(self, spec: ServiceSpec) -> int:
        current = self.status(spec)
        if current.running:
            return int(current.pid)
        if current.pid is not None and self._alive(int(current.pid)) and not self._belongs_to_service(spec, int(current.pid)):
            # The pid file names a process that is not this service. Never signal
            # it, and never let a stale number block the start: drop the file.
            self._clear_pid(spec)
        Path(spec.state_dir).mkdir(parents=True, exist_ok=True)
        Path(spec.log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(spec.log_path, "ab") as log:
            log.write(f"\n--- supervisor start {time.strftime('%Y-%m-%dT%H:%M:%S%z')} ---\n".encode())
            log.flush()
            process = subprocess.Popen(  # noqa: S603 - fixed argv from the service spec, no shell
                list(spec.argv),
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                cwd=spec.state_dir,
                start_new_session=True,
                close_fds=True,
            )
        Path(spec.pid_file).write_text(str(process.pid), encoding="utf-8")
        return process.pid

    def stop(self, spec: ServiceSpec) -> bool:
        current = self.status(spec)
        if current.pid is None:
            return False
        if not self._alive(int(current.pid)):
            self._clear_pid(spec)
            return False
        if not self._belongs_to_service(spec, int(current.pid)):
            # A recycled pid: leave that process alone and forget the number.
            self._clear_pid(spec)
            return False
        pid = int(current.pid)
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        deadline = time.monotonic() + self.term_timeout
        while time.monotonic() < deadline:
            if not self._alive(pid):
                break
            time.sleep(0.05)
        else:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            Path(spec.pid_file).unlink()
        except FileNotFoundError:
            pass
        return True

    @staticmethod
    def _clear_pid(spec: ServiceSpec) -> None:
        try:
            Path(spec.pid_file).unlink()
        except FileNotFoundError:
            pass

    def restart(self, spec: ServiceSpec) -> int:
        self.stop(spec)
        return self.start(spec)
