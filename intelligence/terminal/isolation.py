# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The kernel's own walls around the terminal shell.

The text policy is a first warning, not the wall. The wall is bubblewrap: a new
set of namespaces (user, pid, mount, network, ipc, uts, cgroup), a root built
from a few read-only system directories, and the working folder as the only
place that can be written. The person's home is not mounted at all, and the new
network namespace has nothing in it but a loopback that is down, so a command
that reaches for the network is refused by the kernel rather than by a list of
names.

When bubblewrap is missing, or when the probe shows the walls are not really
there, isolation is unavailable and the terminal refuses to run. There is no
weaker mode, for the same reason a cgroup limit that does not read back is not
a limit.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from intelligence.terminal.session import PATH_VALUE

BWRAP = "bwrap"
# A working shell needs these; nothing else of the host is mounted.
SYSTEM_DIRS = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc")
# What the probe proves before the terminal is allowed to run at all.
PROBE = (
    'set -e; '
    'test -w "$PWD"; '
    'echo probe > "$PWD/.momo-probe"; rm -f "$PWD/.momo-probe"; '
    'if echo escape > /usr/momo-escape 2>/dev/null; then exit 20; fi; '
    'if echo escape > /etc/momo-escape 2>/dev/null; then exit 23; fi; '
    'if [ -d /home ] && [ -n "$(ls -A /home 2>/dev/null)" ]; then exit 21; fi; '
    'if [ -d /root ] && [ -n "$(ls -A /root 2>/dev/null)" ]; then exit 22; fi; '
    'command -v python3 >/dev/null 2>&1; '
    'python3 -c "import socket,sys;s=socket.socket();s.settimeout(2);'
    'sys.exit(1 if s.connect_ex((\'1.1.1.1\',80))==0 else 0)" || exit 24; '
    'exit 0'
)


class IsolationUnavailable(RuntimeError):
    """Raised when the kernel walls this terminal needs cannot be built."""


@dataclass(frozen=True)
class Isolation:
    """A proven bubblewrap, and the argv that puts a shell behind it."""

    binary: str
    version: str

    def command(self, shell: str, workspace: Path,
                environment: dict[str, str] | None = None) -> list[str]:
        """The argv that runs ``shell`` inside the walls."""
        root = Path(workspace).expanduser().resolve()
        argv = [self.binary, "--unshare-all", "--die-with-parent", "--cap-drop", "ALL",
                "--hostname", "momo-terminal"]
        for directory in SYSTEM_DIRS:
            if Path(directory).exists():
                argv.extend(["--ro-bind", directory, directory])
        argv.extend(["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                     "--dir", "/var", "--dir", "/var/tmp",
                     "--bind", str(root), str(root), "--chdir", str(root), "--clearenv"])
        for name, value in (environment or self.environment(root)).items():
            argv.extend(["--setenv", name, value])
        argv.extend(["--", shell])
        return argv

    @staticmethod
    def environment(workspace: Path) -> dict[str, str]:
        root = str(workspace)
        return {
            "PATH": PATH_VALUE,
            "HOME": root,
            "PWD": root,
            "TERM": "dumb",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PS1": "",
            "MOMO_TERMINAL": "1",
        }

    def as_json(self) -> dict[str, object]:
        return {"bubblewrap": self.binary, "version": self.version,
                "namespaces": ["user", "pid", "mount", "net", "ipc", "uts", "cgroup"]}


_PROBED: dict[str, Isolation | None] = {}


def probe(timeout: float = 20.0, which=shutil.which, run=subprocess.run) -> Isolation | None:
    """A bubblewrap whose walls are proven, or nothing.

    A binary that exists is not isolation: the probe starts a shell inside the
    walls and checks that the working folder is writable, the root is not, the
    person's home is not there, and the network namespace is empty.
    """
    binary = which(BWRAP)
    if not binary:
        return None
    if binary in _PROBED:
        return _PROBED[binary]
    try:
        version = run([binary, "--version"], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    if version.returncode != 0:
        return None
    isolation = Isolation(binary=binary, version=(version.stdout or "").strip())
    with tempfile.TemporaryDirectory() as directory:
        argv = isolation.command("/bin/sh", Path(directory), environment={
            "PATH": PATH_VALUE, "PWD": directory, "HOME": directory,
            "TERM": "dumb", "LC_ALL": "C.UTF-8", "PS1": "",
        })
        try:
            result = run(argv + ["-c", PROBE], capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None
    if result.returncode != 0:
        _PROBED[binary] = None
        return None
    _PROBED[binary] = isolation
    return isolation


def require(isolation: Isolation | None) -> Isolation:
    if isolation is None:
        raise IsolationUnavailable(
            "the terminal will not run without kernel isolation: bubblewrap is missing "
            "or its walls did not hold in the probe"
        )
    return isolation


__all__ = ["BWRAP", "Isolation", "IsolationUnavailable", "PROBE", "SYSTEM_DIRS",
           "probe", "require"]
