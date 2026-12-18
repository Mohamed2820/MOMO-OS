# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""A real shell on a real terminal, inside one folder and inside its limits.

The shell is spawned on a pseudo terminal, so programs that check for a terminal
behave as they would in a terminal: prompts, colours, ``isatty`` and line
editing all work. Three things bound it:

- the working folder is the only place it starts in, and ``HOME`` points there
  too, so a tool that writes to ``~`` writes inside the folder;
- when limits are given, the shell is moved into a cgroup that carries a memory
  and a process limit before it runs a single command, and a limit that does not
  read back is a refusal rather than a promise;
- every command is read until it reports its exit status or the deadline passes,
  and output is capped.

The session speaks in exit codes, not guesses: each command is followed by a
sentinel the shell prints with ``$?``, so the interface knows the command
finished and how it ended.
"""
from __future__ import annotations

import errno
import os
import pty
import re
import select
import signal
import subprocess
import termios
import time
from dataclasses import dataclass
from pathlib import Path

from intelligence.execution.cgroups import CgroupBackend, CgroupLimits

SENTINEL = "__MOMO_DONE__"
CLOSE = "__"
_SENTINEL = re.compile(r"__MOMO_DONE__(\d*)__")
MAX_OUTPUT_BYTES = 64 * 1024
DEFAULT_TIMEOUT = 20.0
SHELLS = ("/bin/sh", "/usr/bin/sh", "/bin/bash", "/usr/bin/bash")
PATH_VALUE = "/usr/local/bin:/usr/bin:/bin"


class TerminalError(RuntimeError):
    """Raised when a shell cannot be started or kept."""


@dataclass(frozen=True)
class Output:
    """What one command produced."""

    text: str
    exit_code: int | None
    truncated: bool
    timed_out: bool
    duration_ms: int

    def as_json(self) -> dict[str, object]:
        return {"output": self.text, "exit_code": self.exit_code,
                "truncated": self.truncated, "timed_out": self.timed_out,
                "duration_ms": self.duration_ms}


def find_shell() -> str:
    """The shell this device has, or a refusal that says so."""
    for candidate in SHELLS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    raise TerminalError("this device has no shell the terminal can start")


class TerminalSession:
    """One shell process, one folder, one set of limits."""

    def __init__(self, workspace: Path, shell: str | None = None,
                 limits: CgroupLimits | None = None,
                 backend: CgroupBackend | None = None,
                 isolation=None,
                 max_output_bytes: int = MAX_OUTPUT_BYTES,
                 default_timeout: float = DEFAULT_TIMEOUT) -> None:
        self.workspace = Path(workspace).expanduser()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.workspace = self.workspace.resolve()
        self.shell = shell or find_shell()
        self.limits = limits
        self.backend = backend
        self.isolation = isolation
        self.max_output_bytes = max_output_bytes
        self.default_timeout = default_timeout
        self._process: subprocess.Popen | None = None
        self._master: int | None = None

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self) -> None:
        """Start the shell if it is not running."""
        if self.alive:
            return
        if self._process is not None:
            self.close()
        move = self._mover()
        master, slave = pty.openpty()
        try:
            self._process = subprocess.Popen(  # noqa: S603 - a fixed shell, no shell=True
                self._argv(), stdin=slave, stdout=slave, stderr=slave,
                cwd=str(self.workspace), env=self._environment(),
                start_new_session=True, preexec_fn=move, close_fds=True,
            )
        except OSError as error:
            os.close(master)
            raise TerminalError(f"the shell did not start: {error}") from error
        finally:
            os.close(slave)
        self._master = master
        # The person's own typing is shown by the interface, so the terminal
        # does not echo it back a second time.
        try:
            attributes = termios.tcgetattr(master)
            attributes[3] = attributes[3] & ~termios.ECHO
            termios.tcsetattr(master, termios.TCSANOW, attributes)
        except termios.error:
            pass
        self._drain()

    def run(self, command: str, timeout: float | None = None) -> Output:
        """Run one command and wait for its exit status or the deadline."""
        if not command.strip():
            raise TerminalError("there is no command to run")
        self.start()
        if self._master is None:
            raise TerminalError("the terminal has no open channel")
        started = time.monotonic()
        deadline = started + (timeout if timeout is not None else self.default_timeout)
        payload = (command.rstrip("\n") + "\n"
                   + f'printf "{SENTINEL}%s{CLOSE}\\n" "$?"\n')
        os.write(self._master, payload.encode("utf-8", "surrogateescape"))
        buffer = bytearray()
        exit_code: int | None = None
        timed_out = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            try:
                ready, _, _ = select.select([self._master], [], [], min(remaining, 0.5))
            except OSError as error:
                if error.errno == errno.EINTR:
                    continue
                raise TerminalError(f"the terminal stopped reading: {error}") from error
            if not ready:
                continue
            try:
                chunk = os.read(self._master, 65536)
            except OSError as error:
                if error.errno in (errno.EIO, errno.EBADF):
                    break
                raise TerminalError(f"the terminal stopped reading: {error}") from error
            if not chunk:
                break
            buffer.extend(chunk)
            found = _SENTINEL.search(buffer.decode("utf-8", "replace"))
            if found is not None:
                exit_code = int(found.group(1)) if found.group(1) else None
                break
        if timed_out:
            self._interrupt()
        text = buffer.decode("utf-8", "replace")
        text = _SENTINEL.sub("", text)
        encoded = text.encode("utf-8", "surrogateescape")
        truncated = len(encoded) > self.max_output_bytes
        if truncated:
            text = encoded[-self.max_output_bytes:].decode("utf-8", "replace")
        return Output(text=text.strip("\n"), exit_code=exit_code, truncated=truncated,
                      timed_out=timed_out,
                      duration_ms=int((time.monotonic() - started) * 1000))

    def close(self) -> None:
        """Stop the shell and its children, and let go of the terminal."""
        process = self._process
        self._process = None
        if process is not None and process.poll() is None:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except OSError:
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        if self._master is not None:
            try:
                os.close(self._master)
            except OSError:
                pass
            self._master = None

    def _interrupt(self) -> None:
        """Stop a command that ran past its deadline, and keep the terminal usable."""
        if self._master is None:
            return
        try:
            os.write(self._master, b"\x03")
        except OSError:
            self.close()
            return
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                ready, _, _ = select.select([self._master], [], [], 0.2)
            except OSError:
                break
            if not ready:
                continue
            try:
                chunk = os.read(self._master, 65536)
            except OSError:
                break
            if not chunk or _SENTINEL.search(chunk.decode("utf-8", "replace")):
                return
        # The shell did not come back: the next command gets a fresh one.
        self.close()

    def _drain(self) -> None:
        """Throw away anything the shell printed before the first command."""
        if self._master is None:
            return
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            try:
                ready, _, _ = select.select([self._master], [], [], 0.05)
            except OSError:
                return
            if not ready:
                return
            try:
                if not os.read(self._master, 65536):
                    return
            except OSError:
                return

    def _argv(self) -> list[str]:
        """The shell itself, or the shell behind the kernel's walls."""
        if self.isolation is None:
            return [self.shell]
        return self.isolation.command(self.shell, self.workspace)

    def _environment(self) -> dict[str, str]:
        return {
            "PATH": PATH_VALUE,
            "HOME": str(self.workspace),
            "PWD": str(self.workspace),
            "TERM": "dumb",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PS1": "",
            "MOMO_TERMINAL": "1",
        }

    def _mover(self):
        """A child hook that puts the shell inside its cgroup, when one is given."""
        if self.backend is None or self.limits is None:
            return None
        if self.backend.kind != "direct" or self.backend.parent is None:
            raise TerminalError(
                "the terminal needs a cgroup it can put the shell in; "
                f"this host offers {self.backend.kind!r}"
            )
        group = self.backend.parent / "momo-terminal"
        try:
            group.mkdir(exist_ok=True)
        except OSError as error:
            raise TerminalError(f"cannot create the terminal cgroup: {error}") from error
        _write_limit(group / "memory.max", str(self.limits.memory_max_bytes))
        swap = group / "memory.swap.max"
        if swap.is_file():
            _write_limit(swap, "0")
        _write_limit(group / "pids.max", str(self.limits.pids_max))
        procs = group / "cgroup.procs"

        def move() -> None:
            with procs.open("w", encoding="utf-8") as handle:
                handle.write(str(os.getpid()))

        return move


def _write_limit(path: Path, value: str) -> None:
    """Write a limit and read it back: a limit that did not stick is no limit."""
    try:
        path.write_text(value, encoding="utf-8")
        applied = path.read_text(encoding="utf-8").strip()
    except OSError as error:
        raise TerminalError(f"cannot set {path.name}: {error}") from error
    if applied != value:
        raise TerminalError(f"{path.name} reads {applied!r} after writing {value!r}")


__all__ = ["CLOSE", "DEFAULT_TIMEOUT", "MAX_OUTPUT_BYTES", "Output", "PATH_VALUE", "SENTINEL",
           "TerminalError", "TerminalSession", "find_shell"]
