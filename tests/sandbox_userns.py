"""Create the user namespace the sandbox tests need, on any util-linux.

The tests place the worker inside a user namespace that maps the caller's uid
to itself. That mapping is not a detail: a process that starts as root inside
its namespace could not tell a refused escalation from a granted one, and a
process mapped to nobody could not read the workspace it is meant to work on.

util-linux learned to write that mapping itself in 2.38 (``--map-users`` and
``--map-groups``). Older hosts still allow unprivileged user namespaces, they
just cannot ask ``unshare`` to write the map, so those hosts reported "user
namespaces are unavailable" and the sandbox tests never ran there.

On such a host this module does what ``unshare`` does, in the same order: it
forks a process that enters the user namespace, writes that process's
``uid_map`` and ``gid_map`` from the outside, and then that process unshares
the remaining namespaces it was asked for before it execs the command. The
order matters. A process that unshared its user namespace and then exec'd a
helper would lose its capabilities in that namespace on exec, and every
namespace it tried to create afterwards would fail with EPERM.

``userns_prefix`` returns the argv prefix to use in place of
``unshare --user``; append the namespace flags and ``--`` and the command,
exactly as with ``unshare``.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

CLONE_NEWNS = 0x00020000
CLONE_NEWIPC = 0x08000000
CLONE_NEWUTS = 0x04000000
CLONE_NEWUSER = 0x10000000
CLONE_NEWPID = 0x20000000
CLONE_NEWNET = 0x40000000

PR_SET_PDEATHSIG = 1
SIGKILL = 9
HELPER = Path(__file__).resolve()

# The unshare flags this helper understands, and the namespace each one asks for.
NAMESPACE_FLAGS = {
    "--mount": CLONE_NEWNS,
    "--pid": CLONE_NEWPID,
    "--net": CLONE_NEWNET,
    "--ipc": CLONE_NEWIPC,
    "--uts": CLONE_NEWUTS,
}
IGNORED_FLAGS = {"--propagation", "unchanged", "--fork", "--kill-child"}

_MAP_USERS: bool | None = None


def supports_map_users() -> bool:
    """True when this host's unshare can write the uid map by itself."""
    global _MAP_USERS
    if _MAP_USERS is None:
        try:
            done = subprocess.run(  # noqa: S603 - a fixed probe, no caller input
                ["unshare", "--help"], capture_output=True, text=True, timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            _MAP_USERS = False
        else:
            _MAP_USERS = "--map-users" in (done.stdout or "") + (done.stderr or "")
    return _MAP_USERS


def userns_prefix(uid: int, gid: int) -> list[str]:
    """argv prefix that starts a user namespace mapping ``uid`` to itself."""
    if supports_map_users():
        return [
            "unshare",
            f"--map-users={uid},{uid},1",
            f"--map-groups={gid},{gid},1",
            "--user",
        ]
    return [sys.executable, str(HELPER), "--uid", str(uid), "--gid", str(gid)]


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _die_with_parent() -> None:
    """Kill this process when the process that started it goes away."""
    try:
        _libc().prctl(PR_SET_PDEATHSIG, SIGKILL, 0, 0, 0)
    except (OSError, AttributeError):
        # Without pdeathsig the namespaces still work; only a killed harness
        # could leave this process behind.
        pass


def _write(path: str, value: str) -> str:
    try:
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(value)
    except OSError as exc:
        return f"{path}: {exc}"
    return ""


def _map_namespace(pid: int, uid: int, gid: int) -> str:
    """Write the id maps the kernel needs before the child may run anything."""
    problem = _write(f"/proc/{pid}/uid_map", f"{uid} {uid} 1")
    if problem:
        return problem
    # An unprivileged writer may not touch gid_map until setgroups is denied.
    problem = _write(f"/proc/{pid}/setgroups", "deny")
    if problem:
        return problem
    return _write(f"/proc/{pid}/gid_map", f"{gid} {gid} 1")


def _split_flags(rest: list[str]) -> tuple[list[str], list[str]]:
    if "--" not in rest:
        return rest, []
    index = rest.index("--")
    return rest[:index], rest[index + 1:]


def _mask_for(flags: list[str]) -> tuple[int, str]:
    mask = 0
    for flag in flags:
        if flag in IGNORED_FLAGS:
            continue
        if flag not in NAMESPACE_FLAGS:
            return 0, f"unsupported flag: {flag}"
        mask |= NAMESPACE_FLAGS[flag]
    return mask, ""


def _enter_namespaces(mask: int) -> str:
    if mask == 0:
        return ""
    try:
        libc = _libc()
    except OSError as exc:
        return f"cannot load libc: {exc}"
    if libc.unshare(mask) != 0:
        return f"unshare({mask:#x}) failed: {os.strerror(ctypes.get_errno())}"
    return ""


def _exec(command: list[str]) -> None:
    try:
        os.execvp(command[0], command)
    except OSError as exc:
        os.write(2, f"sandbox_userns: cannot exec {command[0]}: {exc}\n".encode())
        os._exit(127)


def _run_child(uid: int, gid: int, ready_w: int, ack_r: int, flags: list[str],
               command: list[str]) -> None:  # pragma: no cover - replaced by exec
    """The process that will live inside the namespaces."""
    _die_with_parent()
    problem = _enter_user_namespace()
    if problem:
        os.write(2, f"sandbox_userns: {problem}\n".encode())
        os._exit(125)
    os.write(ready_w, b"1")
    os.close(ready_w)
    os.read(ack_r, 1)
    os.close(ack_r)
    mask, problem = _mask_for(flags)
    if problem:
        os.write(2, f"sandbox_userns: {problem}\n".encode())
        os._exit(2)
    problem = _enter_namespaces(mask)
    if problem:
        os.write(2, f"sandbox_userns: {problem}\n".encode())
        os._exit(125)
    if mask & CLONE_NEWPID:
        # A pid namespace takes effect for the children of the process that
        # unshared it, so the command is started here and this process waits.
        pid = os.fork()
        if pid == 0:
            _die_with_parent()
            _exec(command)
        _, status = os.waitpid(pid, 0)
        os._exit(os.waitstatus_to_exitcode(status))
    _exec(command)


def _enter_user_namespace() -> str:
    try:
        libc = _libc()
    except OSError as exc:
        return f"cannot load libc: {exc}"
    if libc.unshare(CLONE_NEWUSER) != 0:
        return f"unshare(CLONE_NEWUSER) failed: {os.strerror(ctypes.get_errno())}"
    return ""


def run_mapped(uid: int, gid: int, flags: list[str], command: list[str]) -> int:
    """Run ``command`` inside the namespaces ``flags`` name, as ``uid``."""
    ready_r, ready_w = os.pipe()
    ack_r, ack_w = os.pipe()
    pid = os.fork()
    if pid == 0:  # pragma: no cover - the child never returns
        os.close(ready_r)
        os.close(ack_w)
        _run_child(uid, gid, ready_w, ack_r, flags, command)
        os._exit(125)
    os.close(ready_w)
    os.close(ack_r)
    ready = os.read(ready_r, 1)
    os.close(ready_r)
    if ready != b"1":
        os.waitpid(pid, 0)
        return 125
    problem = _map_namespace(pid, uid, gid)
    if problem:
        os.write(2, f"sandbox_userns: {problem}\n".encode())
        os.kill(pid, SIGKILL)
        os.waitpid(pid, 0)
        return 125
    os.write(ack_w, b"1")
    os.close(ack_w)
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status)


def main(argv: list[str]) -> int:
    if len(argv) < 5 or argv[0] != "--uid" or argv[2] != "--gid":
        print("usage: sandbox_userns.py --uid U --gid G [flags] -- <command...>", file=sys.stderr)
        return 2
    uid, gid = int(argv[1]), int(argv[3])
    flags, command = _split_flags(argv[4:])
    if not command:
        print("usage: sandbox_userns.py --uid U --gid G [flags] -- <command...>", file=sys.stderr)
        return 2
    return run_mapped(uid, gid, flags, command)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
