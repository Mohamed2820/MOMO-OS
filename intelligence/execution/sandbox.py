# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Sandbox profiles and capability probes for the tool executor.

A profile is the set of OS mechanisms a worker must run under. The rule here is
fail closed: if the host cannot provide every mechanism a profile names, the
profile is unavailable and the operation is refused. There is no weaker
fallback, and nothing in this module launches a process.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from intelligence.execution.executor_contract import ExecutionPlan

# Syscalls that must never be reachable from a tool worker. The list is
# deliberately explicit and small: the worker is expected to read files, not to
# manage the machine.
DENIED_SYSCALLS = frozenset({
    "mount", "umount2", "pivot_root", "chroot",
    "ptrace", "process_vm_readv", "process_vm_writev",
    "bpf", "perf_event_open", "userfaultfd",
    "init_module", "finit_module", "delete_module", "kexec_load",
    "reboot", "swapon", "swapoff", "setns", "unshare",
    "socket", "socketpair", "connect", "bind", "listen", "accept", "accept4",
    "fork", "vfork", "clone", "clone3", "execve", "execveat",
    "setuid", "setgid", "setreuid", "setregid", "setresuid", "setresgid",
    "capset", "keyctl", "add_key", "request_key",
    "io_uring_setup", "io_uring_enter", "io_uring_register",
    "open_by_handle_at", "name_to_handle_at",
})

REQUIRED_NAMESPACES = frozenset({"user", "pid", "mount", "ipc", "uts", "net"})

# The worker names the mount namespace ``mnt``, as the kernel does. The
# profile vocabulary keeps the readable ``mount`` and translates here so the
# two never drift apart silently.
WORKER_NAMESPACE_NAMES = {"mount": "mnt"}


class SandboxUnavailable(RuntimeError):
    """Raised when the host cannot provide the isolation a profile requires."""


@dataclass(frozen=True)
class SandboxProfile:
    name: str
    namespaces: frozenset[str] = REQUIRED_NAMESPACES
    denied_syscalls: frozenset[str] = DENIED_SYSCALLS
    requires_cgroup_v2: bool = True
    requires_landlock: bool = False
    read_only_root: bool = True
    writable_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.name:
            raise SandboxUnavailable("sandbox profile needs a name")
        unknown = self.namespaces - REQUIRED_NAMESPACES
        if unknown:
            raise SandboxUnavailable(f"unknown namespaces: {', '.join(sorted(unknown))}")
        if not self.namespaces:
            raise SandboxUnavailable("a sandbox profile must isolate at least one namespace")
        if not self.denied_syscalls:
            raise SandboxUnavailable("a sandbox profile must deny at least one syscall")
        for path in self.writable_paths:
            if not path.startswith("/") or ".." in path:
                raise SandboxUnavailable(f"writable path must be absolute and clean: {path!r}")


DEFAULT_PROFILES: tuple[SandboxProfile, ...] = (
    SandboxProfile(name="momo-fs-read"),
    SandboxProfile(name="momo-sys-info", writable_paths=()),
)


@dataclass(frozen=True)
class Capabilities:
    """What this host can actually enforce, as observed - never as configured."""

    user_namespaces: bool = False
    cgroup_v2: bool = False
    seccomp: bool = False
    landlock: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)

    def missing_for(self, profile: SandboxProfile) -> tuple[str, ...]:
        missing: list[str] = []
        if "user" in profile.namespaces and not self.user_namespaces:
            missing.append("user namespaces")
        if profile.requires_cgroup_v2 and not self.cgroup_v2:
            missing.append("cgroup v2")
        if not self.seccomp:
            missing.append("seccomp")
        if profile.requires_landlock and not self.landlock:
            missing.append("landlock")
        return tuple(missing)


def probe_capabilities(root: Path = Path("/")) -> Capabilities:
    """Read the live host. Absent evidence counts as unavailable."""
    notes: list[str] = []
    userns_setting = root / "proc/sys/kernel/unprivileged_userns_clone"
    try:
        user_namespaces = userns_setting.read_text(encoding="utf-8").strip() == "1"
    except OSError:
        # The knob does not exist on kernels that always allow unprivileged
        # user namespaces; require the clone/unshare support instead.
        user_namespaces = (root / "proc/self/ns/user").exists()
        notes.append("unprivileged_userns_clone absent; used /proc/self/ns/user")
    cgroup_v2 = (root / "sys/fs/cgroup/cgroup.controllers").exists()
    seccomp = (root / "proc/sys/kernel/seccomp/actions_avail").exists() or shutil.which("momo-exec") is not None
    landlock = (root / "sys/kernel/security/lsm").exists() and _landlock_listed(root)
    return Capabilities(
        user_namespaces=user_namespaces,
        cgroup_v2=cgroup_v2,
        seccomp=seccomp,
        landlock=landlock,
        notes=tuple(notes),
    )


def _landlock_listed(root: Path) -> bool:
    try:
        listed = (root / "sys/kernel/security/lsm").read_text(encoding="utf-8")
    except OSError:
        return False
    return "landlock" in listed.split(",")


def profile_for(name: str, profiles: tuple[SandboxProfile, ...] = DEFAULT_PROFILES) -> SandboxProfile:
    for profile in profiles:
        if profile.name == name:
            return profile
    raise SandboxUnavailable(f"unknown sandbox profile: {name!r}")


def require_profile(profile: SandboxProfile, capabilities: Capabilities) -> None:
    """Raise unless every mechanism the profile needs is actually available."""
    missing = capabilities.missing_for(profile)
    if missing:
        raise SandboxUnavailable(
            f"profile {profile.name!r} needs {', '.join(missing)}; refusing to run without it"
        )


def worker_command(
    plan: ExecutionPlan,
    profile: SandboxProfile,
    capabilities: Capabilities,
    *,
    supervisor_namespaces: dict[str, int] | None = None,
) -> list[str]:
    """The argv a supervisor would run. Refuses when isolation is unavailable.

    The command is a fixed helper with typed arguments: no shell, no string
    interpolation of caller data, and every budget taken from the plan.

    The supervisor owns two duties the argv cannot express: it creates the
    namespaces the profile names, and it starts the worker as a child of that
    namespace rather than as PID 1, because the worker verifies its namespaces
    by comparing /proc/self/ns with /proc/1/ns and refuses when they match.
    """
    require_profile(profile, capabilities)
    if plan.sandbox_profile != profile.name:
        raise SandboxUnavailable(
            f"plan wants profile {plan.sandbox_profile!r}, got {profile.name!r}"
        )
    if plan.network != "none":
        raise SandboxUnavailable("only network-free operations may run")
    if not supervisor_namespaces:
        raise SandboxUnavailable(
            "the supervisor must report its own namespace inodes; without them the worker "
            "cannot tell isolation from the inside and will refuse"
        )
    command = [
        "/usr/bin/momo-exec",
        "--profile", profile.name,
        "--namespaces", ",".join(sorted(WORKER_NAMESPACE_NAMES.get(name, name)
                                        for name in profile.namespaces)),
        "--deny-syscalls", ",".join(sorted(profile.denied_syscalls)),
        "--timeout-seconds", str(plan.timeout_seconds),
        "--memory-mb", str(plan.max_memory_mb),
        "--max-processes", str(plan.max_processes),
        "--idempotency-key", plan.idempotency_key,
        "--operation", plan.operation_id,
        "--arguments-sha256", plan.digest,
    ]
    command.extend([
        "--namespace-inodes",
        ",".join(f"{WORKER_NAMESPACE_NAMES.get(name, name)}={supervisor_namespaces[name]}"
                 for name in sorted(supervisor_namespaces)),
    ])
    if profile.read_only_root:
        command.append("--read-only-root")
    for path in profile.writable_paths:
        command.extend(["--writable", path])
    command.extend(["--", plan.operation_id])
    for name in sorted(plan.arguments):
        value = plan.arguments[name]
        if isinstance(value, bool):
            command.extend([f"--arg-{name}", "true" if value else "false"])
        else:
            command.extend([f"--arg-{name}", str(value)])
    return command


def describe(capabilities: Capabilities) -> dict[str, object]:
    """Machine-readable capability report for the CLI and the boot log."""
    return {
        "user_namespaces": capabilities.user_namespaces,
        "cgroup_v2": capabilities.cgroup_v2,
        "seccomp": capabilities.seccomp,
        "landlock": capabilities.landlock,
        "notes": list(capabilities.notes),
        "tool_execution": "disabled",
    }


__all__ = [
    "Capabilities",
    "DEFAULT_PROFILES",
    "DENIED_SYSCALLS",
    "REQUIRED_NAMESPACES",
    "SandboxProfile",
    "SandboxUnavailable",
    "describe",
    "probe_capabilities",
    "profile_for",
    "require_profile",
    "worker_command",
]
