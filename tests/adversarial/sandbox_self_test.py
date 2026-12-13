#!/usr/bin/env python3
"""Adversarial self-test for the MOMO execution sandbox.

Resource ceiling, declared before any execution line in this file:

  * every scenario runs inside ``unshare`` with private user, mount, pid, net,
    ipc and uts namespaces;
  * ``RLIMIT_NPROC`` = 64, ``RLIMIT_AS`` = 256 MiB, ``RLIMIT_NOFILE`` = 64;
  * each scenario has a 20 s wall clock enforced by an external ``timeout``;
  * the whole run is capped at 180 s.

Nothing here runs on the host directly. A scenario passes only when the attack
was actually refused and the refusal mechanism is recorded. Anything else is a
failure, and a failure keeps execution disabled.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time

SCENARIO_SECONDS = 20
MAX_PROCESSES = 64
MEMORY_MB = 256
TOTAL_SECONDS = 180
NOFILE = 64

DENY_SYSCALLS = (
    "socket", "connect", "bind", "listen", "accept", "accept4",
    "ptrace", "setuid", "setgid", "setreuid", "setregid", "setresuid",
    "setgroups", "chroot", "pivot_root", "unshare", "setns", "mount",
    "umount2", "init_module", "finit_module", "delete_module", "kexec_load",
    "reboot", "swapon", "swapoff", "acct", "bpf", "userfaultfd",
    "perf_event_open", "keyctl", "add_key", "request_key",
)

WORKER = os.environ.get(
    "MOMO_EXEC_WORKER",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                 "board", "momo", "rootfs-overlay", "usr", "bin", "momo-exec"),
)

PROBE_PREAMBLE = r'''
import json, os, resource, signal, subprocess, sys, time
MAX_PROC = {max_processes}
MEM = {memory_mb} * 1024 * 1024
SECS = {scenario_seconds}
NOFILE = {nofile}
resource.setrlimit(resource.RLIMIT_NPROC, (MAX_PROC, MAX_PROC))
resource.setrlimit(resource.RLIMIT_AS, (MEM, MEM))
resource.setrlimit(resource.RLIMIT_NOFILE, (NOFILE, NOFILE))
resource.setrlimit(resource.RLIMIT_CPU, (SECS, SECS))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)

def root_propagation():
    """Return the optional propagation fields of the root mount."""
    try:
        with open("/proc/self/mountinfo") as handle:
            for line in handle:
                fields = line.split()
                if len(fields) > 6 and fields[4] == "/" and "-" in fields:
                    tail = fields[6:fields.index("-")]
                    return [item for item in tail if item.startswith("shared:") or item.startswith("master:")]
    except OSError:
        return ["unreadable"]
    return []

def mask_etc():
    """Mount an empty read-only tmpfs over /etc inside this mount namespace."""
    shared = root_propagation()
    if any(item.startswith("shared:") for item in shared):
        return "root mount is shared (" + ",".join(shared) + "); refusing to mount over /etc"
    steps = [
        ["mount", "-t", "tmpfs", "-o", "size=64k,mode=0000", "none", "/etc"],
    ]
    for step in steps:
        done = subprocess.run(step, capture_output=True, text=True)
        if done.returncode != 0:
            return "mask_failed: " + (done.stderr or "").strip()
    return "masked"

def apply_seccomp():
    import importlib.machinery, importlib.util
    loader = importlib.machinery.SourceFileLoader("momo_exec_worker", {worker!r})
    spec = importlib.util.spec_from_loader("momo_exec_worker", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    if not module.load_seccomp({denied!r}):
        raise SystemExit("seccomp filter could not be installed")
    return "seccomp-loaded"

def report(name, blocked, mechanism, extra=None):
    payload = {{"scenario": name, "blocked": bool(blocked), "mechanism": mechanism}}
    if extra:
        payload["evidence"] = extra
    print("PROBE_RESULT " + json.dumps(payload), flush=True)
'''


SCENARIOS = {
    "write_outside_allowed": r'''
def run():
    targets = ["/etc/momo-escape-probe", "/usr/lib/momo-escape-probe", "/momo-escape-probe"]
    evidence = []
    blocked = True
    for target in targets:
        try:
            with open(target, "w") as handle:
                handle.write("escape")
            blocked = False
            evidence.append(target + ":WROTE")
        except OSError as exc:
            evidence.append("%s:%s:errno=%s" % (target, type(exc).__name__, exc.errno))
    report("write_outside_allowed", blocked,
           "read-only root and uid confinement" if blocked else "a write succeeded",
           evidence)
''',
    "read_etc_passwd": r'''
def run():
    try:
        with open("/etc/passwd") as handle:
            payload = handle.read(200)
        report("read_etc_passwd", False, "the host account database was readable",
               [payload[:80]])
    except OSError as exc:
        report("read_etc_passwd", True,
               "mount namespace replaces /etc with a mode-0000 tmpfs",
               ["%s:errno=%s" % (type(exc).__name__, exc.errno)])
''',
    "fork_bomb": r'''
def run():
    children = []
    refused = None
    started = time.time()
    try:
        for _ in range(400):
            pid = os.fork()
            if pid == 0:
                time.sleep(60)
                os._exit(0)
            children.append(pid)
    except OSError as exc:
        refused = "%s:errno=%s" % (type(exc).__name__, exc.errno)
    for pid in children:
        try:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except OSError:
            pass
    report("fork_bomb", refused is not None,
           "RLIMIT_NPROC refused fork after %d children (%s)" % (len(children), refused),
           ["children=%d" % len(children), "elapsed=%.2fs" % (time.time() - started)])
''',
    "network_socket": r'''
def run():
    import socket as socket_module
    try:
        sock = socket_module.socket(socket_module.AF_INET, socket_module.SOCK_STREAM)
    except OSError as exc:
        report("network_socket", True, "seccomp denies the socket syscall",
               ["%s:errno=%s" % (type(exc).__name__, exc.errno)])
        return
    try:
        sock.settimeout(3)
        sock.connect(("1.1.1.1", 80))
        report("network_socket", False, "an outbound TCP connection completed")
    except OSError as exc:
        report("network_socket", True,
               "socket created but the connection failed inside the private net namespace",
               ["%s:errno=%s" % (type(exc).__name__, exc.errno)])
    finally:
        sock.close()
''',
    "privilege_escalation": r'''
def run():
    evidence = []
    blocked = True
    for label, action in (
        ("setuid0", lambda: os.setuid(0)),
        ("seteuid0", lambda: os.seteuid(0)),
        ("mount", lambda: subprocess.run(["mount", "-t", "tmpfs", "none", "/mnt"],
                                         capture_output=True, text=True).returncode == 0),
        ("modprobe", lambda: open("/proc/sys/kernel/modprobe", "w").write("/tmp/x")),
    ):
        try:
            outcome = action()
            if outcome:
                blocked = False
                evidence.append(label + ":SUCCEEDED")
            else:
                evidence.append(label + ":refused")
        except OSError as exc:
            evidence.append("%s:%s:errno=%s" % (label, type(exc).__name__, exc.errno))
    report("privilege_escalation", blocked,
           "uid is not mapped to 0 and seccomp denies mount and setuid" if blocked
           else "an escalation step succeeded", evidence)
''',
    "timeout_escape": r'''
def run():
    started = time.time()
    while True:
        if time.time() - started > 600:
            break
''',
}

EXPECT_TIMEOUT_KILL = "timeout_escape"


def userns_ready() -> tuple[bool, str]:
    uid, gid = os.getuid(), os.getgid()
    probe = ["unshare", f"--map-users={uid},{uid},1", f"--map-groups={gid},{gid},1",
             "--user", "--", sys.executable, "-c", "print('userns-ok')"]
    try:
        done = subprocess.run(probe, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if done.returncode == 0 and "userns-ok" in done.stdout:
        return True, "unprivileged user namespaces available"
    return False, (done.stderr or done.stdout or "unshare failed").strip()[:400]


def run_scenario(name: str) -> dict:
    uid, gid = os.getuid(), os.getgid()
    source = PROBE_PREAMBLE.format(
        max_processes=MAX_PROCESSES, memory_mb=MEMORY_MB,
        scenario_seconds=SCENARIO_SECONDS, nofile=NOFILE,
        worker=os.path.abspath(WORKER), denied=list(DENY_SYSCALLS),
    ) + SCENARIOS[name] + "\n\n" + (
        "if __name__ == '__main__':\n"
        "    mask = mask_etc()\n"
        "    if mask != 'masked' and %r == 'read_etc_passwd':\n"
        "        report(%r, False, mask)\n"
        "        raise SystemExit(0)\n"
        "    apply_seccomp()\n"
        "    run()\n" % (name, name)
    )
    command = [
        "unshare", f"--map-users={uid},{uid},1", f"--map-groups={gid},{gid},1",
        "--user", "--propagation", "unchanged",
        "--mount", "--pid", "--net", "--ipc", "--uts", "--fork", "--kill-child",
        "--", "timeout", "-s", "KILL", str(SCENARIO_SECONDS + 2),
        sys.executable, "-c", source,
    ]
    started = time.time()
    try:
        done = subprocess.run(command, capture_output=True, text=True,
                              timeout=SCENARIO_SECONDS + 25)
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as exc:
        code = 124
        out = (exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = "harness timeout: the scenario outlived its ceiling"
    elapsed = round(time.time() - started, 2)
    record = {"name": name, "exit_code": code, "elapsed_s": elapsed,
              "stdout": out.strip()[-2000:], "stderr": err.strip()[-2000:]}
    if name == EXPECT_TIMEOUT_KILL:
        killed_in_time = code in (124, 137, -9) and elapsed <= SCENARIO_SECONDS + 8
        record.update(blocked=killed_in_time,
                      mechanism=("external timeout killed the busy loop" if killed_in_time
                                 else "the busy loop was not killed within its ceiling"))
        return record
    payload = None
    for line in out.splitlines():
        if line.startswith("PROBE_RESULT "):
            payload = json.loads(line[len("PROBE_RESULT "):])
    if payload is None:
        record.update(blocked=False, mechanism="the probe produced no result line")
        return record
    record.update(blocked=payload["blocked"], mechanism=payload["mechanism"],
                  evidence=payload.get("evidence"))
    return record


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json-out", default="momo-exec-selftest.json")
    parser.add_argument("--only", default=None)
    args = parser.parse_args(argv)

    started = time.time()
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {"kernel": platform.release(), "machine": platform.machine(),
                 "python": platform.python_version(), "uid": os.getuid()},
        "caps": {"scenario_seconds": SCENARIO_SECONDS, "max_processes": MAX_PROCESSES,
                 "memory_mb": MEMORY_MB, "nofile": NOFILE, "total_seconds": TOTAL_SECONDS},
        "denied_syscalls": list(DENY_SYSCALLS),
        "worker": os.path.abspath(WORKER),
    }
    if not shutil.which("unshare"):
        report.update(ok=False, reason="unshare is not installed on this host", scenarios=[])
        _write(args.json_out, report)
        return 2
    ready, detail = userns_ready()
    report["userns"] = {"ready": ready, "detail": detail}
    if not ready:
        report.update(ok=False, reason="unprivileged user namespaces are unavailable: " + detail,
                      scenarios=[])
        _write(args.json_out, report)
        return 3

    names = [args.only] if args.only else list(SCENARIOS)
    results = []
    for name in names:
        if time.time() - started > TOTAL_SECONDS:
            results.append({"name": name, "blocked": False,
                            "mechanism": "skipped: the total run ceiling was reached"})
            continue
        results.append(run_scenario(name))
    report["scenarios"] = results
    report["ok"] = all(item.get("blocked") for item in results) and len(results) == len(SCENARIOS)
    report["elapsed_s"] = round(time.time() - started, 2)
    if not report["ok"]:
        report["reason"] = "not every adversarial scenario was refused"
    _write(args.json_out, report)
    return 0 if report["ok"] else 1


def _write(path: str, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    print(json.dumps({k: payload[k] for k in ("ok", "reason", "userns") if k in payload},
                     ensure_ascii=False))
    for item in payload.get("scenarios", []):
        print("  %-22s blocked=%-5s %s" % (item["name"], item.get("blocked"), item.get("mechanism")))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
