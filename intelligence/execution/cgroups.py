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
"""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

MIB = 1024 * 1024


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


def _probe_direct(root: Path) -> CgroupBackend | None:
    if not (root / "sys/fs/cgroup/cgroup.controllers").exists():
        return None
    candidates: list[Path] = []
    current = _current_cgroup(root)
    if current is not None:
        candidates.append(current)
    candidates.append(root / "sys/fs/cgroup")
    for parent in candidates:
        probe = parent / f"momo-probe-{os.getpid()}"
        try:
            probe.mkdir()
        except OSError:
            continue
        try:
            probe.rmdir()
        except OSError:
            pass
        return CgroupBackend("direct", f"can create a cgroup under {parent}", parent)
    return None


def _probe_systemd() -> CgroupBackend | None:
    binary = shutil.which("systemd-run")
    if binary is None:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - fixed binary, fixed arguments
            [binary, "--user", "--scope", "--quiet", "--property=MemoryMax=64M", "true"],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return CgroupBackend("systemd", "systemd-run --user --scope accepts memory limits")


def detect(root: Path = Path("/")) -> tuple[CgroupBackend | None, str]:
    """Return the backend this host can really apply, or why there is none."""
    direct = _probe_direct(root)
    if direct is not None:
        return direct, direct.detail
    systemd = _probe_systemd()
    if systemd is not None:
        return systemd, systemd.detail
    return None, (
        "no cgroup v2 parent is writable and systemd-run cannot start a scope; "
        "refusing to run without a memory and process limit"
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
        group = parent / f"momo-worker-{os.getpid()}"
        try:
            group.mkdir()
        except OSError as error:
            raise CgroupUnavailable(f"cannot create the worker cgroup: {error}") from error
        try:
            self._write(group / "memory.max", str(self.limits.memory_max_bytes))
            self._write(group / "memory.swap.max", "0", optional=True)
            self._write(group / "pids.max", str(self.limits.pids_max))
            procs = group / "cgroup.procs"

            def move_child() -> None:
                with procs.open("w", encoding="utf-8") as handle:
                    handle.write(str(os.getpid()))

            return subprocess.run(  # noqa: S603 - argv is a fixed helper plus typed arguments
                argv, capture_output=True, text=True, timeout=timeout,
                cwd=cwd, env=env, preexec_fn=move_child,
            )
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
    "describe",
    "detect",
]
