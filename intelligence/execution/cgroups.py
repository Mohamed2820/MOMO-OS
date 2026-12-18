# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Apply real cgroup v2 limits to a worker, or refuse to run it.

Two backends, tried in this order:

1. ``direct``: create a cgroup under a parent this process may write, set the
   limits, and move the child into it.
2. ``systemd``: start the child in a transient scope with the limits as scope
   properties.

Neither available means the operation is refused. There is no third path and no
run without limits: an unmeasured process is exactly what this module exists to
prevent. ``systemd-run`` is a CI convenience, not the product path; the MOMO
image is Buildroot and may not carry systemd at all.

A backend is only accepted after it proves it applies the limit, not after it
accepts the request: the direct backend reads ``memory.max`` and ``pids.max``
back from the child cgroup, and the systemd backend reads the limit from inside
a scope it just started. GitHub's own runners accepted ``MemoryMax`` on a user
scope and enforced nothing, which is exactly the case this check exists for.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

MIB = 1024 * 1024
LIMIT_FILES = ("memory.max", "pids.max")
CONTROLLERS = ("memory", "pids")
# A delegated subtree the operator prepared for MOMO: a cgroup the runtime user
# may create children in. CI provisions it; an appliance can hand it over at
# boot. It is tried before the process's own cgroup because it is the one the
# platform made writable on purpose.
DELEGATED_ROOT = Path("/sys/fs/cgroup/momo")
DELEGATED_ENV = "MOMO_CGROUP_ROOT"

_PROBE_SCRIPT = (
    'p=$(sed -n "s/^0:://p" /proc/self/cgroup); '
    '[ -n "$p" ] || exit 97; '
    'cat "/sys/fs/cgroup$p/memory.max"'
)


class CgroupUnavailable(RuntimeError):
    """Raised when no backend can apply the limits this run needs."""


@dataclass(frozen=True)
class CgroupLimits:
    memory_max_bytes: int
    pids_max: int

    def __post_init__(self) -> None:
        if not isinstance(self.memory_max_bytes, int) or self.memory_max_bytes < MIB:
            raise CgroupUnavailable("a memory limit below 1 MiB is not a limit")
        if not isinstance(self.pids_max, int) or self.pids_max < 1:
            raise CgroupUnavailable("a process limit below 1 is not a limit")

    @classmethod
    def from_plan(cls, plan) -> CgroupLimits:
        memory_mb = getattr(plan, "max_memory_mb", None)
        processes = getattr(plan, "max_processes", None)
        if not isinstance(memory_mb, int) or memory_mb < 1:
            raise CgroupUnavailable("the plan carries no usable memory budget")
        if not isinstance(processes, int) or processes < 1:
            raise CgroupUnavailable("the plan carries no usable process budget")
        return cls(memory_max_bytes=memory_mb * MIB, pids_max=processes)


@dataclass(frozen=True)
class CgroupBackend:
    kind: str
    detail: str
    parent: Path | None = None


def _current_cgroup(root: Path) -> Path | None:
    try:
        line = (root / "proc/self/cgroup").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not line.startswith("0::"):
        return None
    relative = line[3:].strip("/")
    return root / "sys/fs/cgroup" / relative if relative else root / "sys/fs/cgroup"


def candidate_parents(root: Path = Path("/")) -> tuple[Path, ...]:
    """Where a child cgroup could be created, most specific first."""
    candidates: list[Path] = []
    if str(root) == "/":
        override = os.environ.get(DELEGATED_ENV)
        if override:
            candidates.append(Path(override))
        candidates.append(DELEGATED_ROOT)
    current = _current_cgroup(root)
    if current is not None:
        candidates.append(current)
    candidates.append(root / "sys/fs/cgroup")
    return tuple(dict.fromkeys(candidates))


def _enable_controllers(parent: Path) -> None:
    """Ask the parent to hand its children the memory and pids controllers."""
    control = parent / "cgroup.subtree_control"
    try:
        current = control.read_text(encoding="utf-8").split()
    except OSError:
        return
    missing = [name for name in CONTROLLERS if f"+{name}" not in current]
    if not missing:
        return
    try:
        control.write_text(" ".join(f"+{name}" for name in missing), encoding="utf-8")
    except OSError:
        # The write is best effort: the probe below decides, not this call.
        pass


def probe_direct(root: Path = Path("/")) -> CgroupBackend | None:
    """Accept the direct backend only if a child cgroup takes both limits."""
    if not (root / "sys/fs/cgroup/cgroup.controllers").exists():
        return None
    for parent in candidate_parents(root):
        if not parent.is_dir():
            continue
        _enable_controllers(parent)
        probe = parent / f"momo-probe-{os.getpid()}"
        try:
            probe.mkdir()
        except OSError:
            continue
        try:
            writable = all(
                (probe / name).is_file() and os.access(probe / name, os.W_OK)
                for name in LIMIT_FILES
            )
            swap = (probe / "memory.swap.max").is_file()
        finally:
            try:
                probe.rmdir()
            except OSError:
                pass
        if writable:
            note = "with a swap limit" if swap else "with no swap limit file"
            return CgroupBackend("direct", f"a child cgroup under {parent} takes both limits, {note}", parent)
    return None


def probe_systemd() -> CgroupBackend | None:
    """Accept the systemd backend only if a scope really applies MemoryMax."""
    binary = shutil.which("systemd-run")
    if binary is None:
        return None
    wanted = 64 * MIB
    try:
        result = subprocess.run(  # noqa: S603 - fixed binary, fixed arguments
            [binary, "--user", "--scope", "--quiet", "--collect",
             f"--property=MemoryMax={wanted}", "--property=MemorySwapMax=0",
             "/bin/sh", "-c", _PROBE_SCRIPT],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    if result.stdout.strip() != str(wanted):
        return None
    return CgroupBackend("systemd", f"systemd-run --user --scope applies MemoryMax={wanted}")


def detect(root: Path = Path("/")) -> tuple[CgroupBackend | None, str]:
    """Return the backend this host can really apply, or why there is none."""
    direct = probe_direct(root)
    if direct is not None:
        return direct, direct.detail
    systemd = probe_systemd()
    if systemd is not None:
        return systemd, systemd.detail
    return None, (
        "no writable cgroup v2 parent takes memory.max and pids.max and no systemd "
        "scope applies MemoryMax; refusing to run without a memory and process limit"
    )


class CgroupRunner:
    """Run one command under a memory and process limit, or not at all."""

    def __init__(self, backend: CgroupBackend | None, limits: CgroupLimits,
                 root: Path = Path("/")) -> None:
        if backend is None:
            raise CgroupUnavailable("no cgroup backend is available on this host")
        if backend.kind not in {"direct", "systemd"}:
            raise CgroupUnavailable(f"unknown cgroup backend: {backend.kind!r}")
        self.backend = backend
        self.limits = limits
        self.root = root

    def run(self, argv: list[str], *, timeout: float, cwd: str | None = None,
            env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        if not argv:
            raise CgroupUnavailable("a cgroup run needs a command")
        if self.backend.kind == "systemd":
            return self._run_systemd(argv, timeout=timeout, cwd=cwd, env=env)
        return self._run_direct(argv, timeout=timeout, cwd=cwd, env=env)

    def _run_systemd(self, argv, *, timeout, cwd, env) -> subprocess.CompletedProcess:
        binary = shutil.which("systemd-run")
        if binary is None:
            raise CgroupUnavailable("systemd-run disappeared after detection")
        command = [
            binary, "--user", "--scope", "--quiet", "--collect",
            f"--property=MemoryMax={self.limits.memory_max_bytes}",
            "--property=MemorySwapMax=0",
            f"--property=TasksMax={self.limits.pids_max}",
            "--",
            *argv,
        ]
        return subprocess.run(  # noqa: S603 - argv is a fixed helper plus typed arguments
            command, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env,
        )

    def _run_direct(self, argv, *, timeout, cwd, env) -> subprocess.CompletedProcess:
        parent = self.backend.parent
        if parent is None:
            raise CgroupUnavailable("the direct backend lost its parent cgroup")
        _enable_controllers(parent)
        group = parent / f"momo-worker-{os.getpid()}"
        try:
            group.mkdir()
        except OSError as error:
            raise CgroupUnavailable(f"cannot create the worker cgroup: {error}") from error
        try:
            self._write_checked(group / "memory.max", str(self.limits.memory_max_bytes))
            swap = group / "memory.swap.max"
            if swap.is_file():
                self._write_checked(swap, "0")
            self._write_checked(group / "pids.max", str(self.limits.pids_max))
            procs = group / "cgroup.procs"
            # preexec_fn runs in the child, where a failure surfaces only as a
            # bare SubprocessError in the parent. The child leaves its reason in
            # a file so the refusal can say what actually went wrong.
            reason = Path(tempfile.gettempdir()) / f"momo-move-{os.getpid()}.err"

            def move_child() -> None:
                try:
                    with procs.open("w", encoding="utf-8") as handle:
                        handle.write(str(os.getpid()))
                except OSError as error:
                    try:
                        reason.write_text(str(error), encoding="utf-8")
                    except OSError:
                        pass
                    raise

            try:
                return subprocess.run(  # noqa: S603 - fixed helper plus typed arguments
                    argv, capture_output=True, text=True, timeout=timeout,
                    cwd=cwd, env=env, preexec_fn=move_child,
                )
            except subprocess.SubprocessError as error:
                detail = ""
                try:
                    detail = reason.read_text(encoding="utf-8").strip()
                except OSError:
                    pass
                raise CgroupUnavailable(
                    f"cannot move the worker into {group.name}: {detail or error}"
                ) from error
        finally:
            try:
                group.rmdir()
            except OSError:
                pass

    @staticmethod
    def _write(path: Path, value: str, optional: bool = False) -> None:
        try:
            path.write_text(value, encoding="utf-8")
        except OSError as error:
            if optional:
                return
            raise CgroupUnavailable(f"cannot write {path.name}: {error}") from error

    def _write_checked(self, path: Path, value: str) -> None:
        """Write a limit and read it back; a limit that did not stick is no limit."""
        self._write(path, value)
        try:
            applied = path.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise CgroupUnavailable(f"cannot read back {path.name}: {error}") from error
        if applied != value:
            raise CgroupUnavailable(f"{path.name} reads {applied!r} after writing {value!r}")


def describe(backend: CgroupBackend | None, detail: str) -> dict[str, object]:
    return {
        "cgroup_backend": backend.kind if backend is not None else None,
        "cgroup_detail": detail,
        "limits_enforced": backend is not None,
    }


__all__ = [
    "CgroupBackend",
    "CgroupLimits",
    "CgroupRunner",
    "CgroupUnavailable",
    "candidate_parents",
    "describe",
    "detect",
    "probe_direct",
    "probe_systemd",
]
