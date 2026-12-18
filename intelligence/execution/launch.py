# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Compose the sandbox command with the cgroup that enforces its budgets.

``worker_command`` answers what a supervisor runs. This module answers what that
run is contained by, and it refuses when the host cannot really apply the
limits the plan names. The composition is the whole point: a plan carrying a
memory and process budget is not a limit until a cgroup holds the process, so a
supervisor calls :func:`prepare` once and :func:`run` once rather than
assembling the two halves by hand and getting one of them wrong.

Nothing here launches anything on its own: :func:`prepare` returns the argv and
the limits, and :func:`run` is the single call that starts the process.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from intelligence.execution.cgroups import (
    CgroupBackend,
    CgroupLimits,
    CgroupRunner,
    CgroupUnavailable,
    detect,
)
from intelligence.execution.executor_contract import ExecutionPlan
from intelligence.execution.sandbox import Capabilities, SandboxProfile, worker_command


@dataclass(frozen=True)
class PreparedRun:
    """A worker command and the cgroup that must hold it while it runs."""

    argv: tuple[str, ...]
    limits: CgroupLimits
    backend: CgroupBackend

    def describe(self) -> dict[str, object]:
        return {
            "argv0": self.argv[0] if self.argv else None,
            "memory_max_bytes": self.limits.memory_max_bytes,
            "pids_max": self.limits.pids_max,
            "cgroup_backend": self.backend.kind,
            "cgroup_detail": self.backend.detail,
        }


def prepare(
    plan: ExecutionPlan,
    profile: SandboxProfile,
    capabilities: Capabilities,
    *,
    supervisor_namespaces: dict[str, int] | None = None,
    root: Path = Path("/"),
    probe=detect,
) -> PreparedRun:
    """Build the sandboxed command and the limits, or refuse.

    Refusal order is deliberate: the sandbox comes first, because a plan that
    cannot be isolated is refused whatever the cgroups look like. When the host
    has no cgroup backend, the run is refused rather than started unmeasured.
    """
    argv = worker_command(
        plan, profile, capabilities, supervisor_namespaces=supervisor_namespaces,
    )
    limits = CgroupLimits.from_plan(plan)
    backend, detail = probe(root)
    if backend is None:
        raise CgroupUnavailable(detail)
    return PreparedRun(argv=tuple(argv), limits=limits, backend=backend)


def run(
    prepared: PreparedRun,
    *,
    timeout: float,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    root: Path = Path("/"),
) -> subprocess.CompletedProcess:
    """Start the prepared command inside its cgroup, or not at all."""
    runner = CgroupRunner(prepared.backend, prepared.limits, root=root)
    return runner.run(list(prepared.argv), timeout=timeout, cwd=cwd, env=env)


__all__ = ["PreparedRun", "prepare", "run"]
