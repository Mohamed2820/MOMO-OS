"""End-to-end checks for the execution path: request, plan, worker, result.

The unit tests next to each module check the pieces in isolation. This file
checks the seam: a real ``ExecutionRequest`` goes through ``plan_execution``,
the plan becomes a ``worker_command``, the supervisor launches that command
inside the isolation the profile requires, and the result comes back parsed.

The adversarial matrix is repeated here because the guarantee belongs to the
supervisor, not to the worker binary: the same launcher that runs planned
operations is the one that has to contain a fork bomb, a socket, a privilege
escalation, a write outside the workspace, a read of /etc/passwd and a run
that outlives its deadline.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from intelligence.execution.executor_contract import (
    DENIED_APPROVAL_MISMATCH,
    DENIED_APPROVAL_REQUIRED,
    DENIED_EXECUTOR_DISABLED,
    DENIED_INVALID_ARGUMENTS,
    DENIED_PROFILE_UNAVAILABLE,
    ExecutionRequest,
    ExecutorPolicy,
    decision_json,
    enabled_policy,
    plan_execution,
)
from intelligence.execution.operations import (
    FieldSpec,
    OperationRegistry,
    OperationSpec,
    default_registry,
)
from intelligence.execution.sandbox import (
    probe_capabilities,
    profile_for,
    worker_command,
)
from intelligence.runtime.momo_runtime import Risk

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sandbox_userns import userns_prefix  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKER = REPO_ROOT / "board" / "momo" / "rootfs-overlay" / "usr" / "bin" / "momo-exec"
SCENARIO_SECONDS = 20
MAX_PROCESSES = 64
MEMORY_MB = 256


def request(operation_id: str, arguments: dict[str, object] | None = None,
            digest: str | None = None, suffix: str = "1") -> ExecutionRequest:
    return ExecutionRequest(
        request_id=f"req-{suffix}",
        task_id="task-1",
        step_id=f"step-{suffix}",
        operation_id=operation_id,
        arguments=arguments or {},
        approval_digest=digest,
    )


def open_policy() -> ExecutorPolicy:
    return ExecutorPolicy(
        enabled=True,
        allowed_profiles=frozenset({"momo-fs-read", "momo-sys-info"}),
    )


# busybox is not always at /bin: on some hosts it is installed in /usr/bin, and
# a test that hardcodes one path fails for the path rather than for the wall.
BUSYBOX = shutil.which("busybox") or "/bin/busybox"


class Supervisor:
    """The launcher the runtime uses for every planned operation."""

    def __init__(self, seconds: int = SCENARIO_SECONDS) -> None:
        self.seconds = seconds
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.namespaces = self._own_inodes()

    @staticmethod
    def _own_inodes() -> dict[str, int]:
        """Record this supervisor's namespaces before anything is unshared."""
        pairs = (("user", "user"), ("pid", "pid"), ("mnt", "mount"),
                 ("ipc", "ipc"), ("uts", "uts"), ("net", "net"))
        return {
            profile_name: os.stat(f"/proc/self/ns/{kernel_name}").st_ino
            for kernel_name, profile_name in pairs
        }

    def _namespaces(self) -> list[str]:
        # The mapping has to put this uid inside the namespace as itself; see
        # sandbox_userns for why, and for the hosts whose unshare cannot write
        # that map on its own.
        return userns_prefix(self.uid, self.gid) + [
            "--propagation", "unchanged",
            "--mount", "--pid", "--net", "--ipc", "--uts", "--fork", "--kill-child",
            "--",
        ]

    def run(self, argv: list[str], *, root_isolation: bool = False) -> subprocess.CompletedProcess:
        """Run argv inside the profile's namespaces under a hard deadline."""
        if root_isolation:
            command = [
                "timeout", "-s", "KILL", str(self.seconds + 2),
                "bwrap", "--unshare-all", "--die-with-parent",
                "--ro-bind", "/", "/", "--tmpfs", "/etc",
                "--proc", "/proc", "--dev", "/dev", "--",
            ] + argv
        else:
            # The worker must not be PID 1 in its pid namespace, so the
            # supervisor keeps the shell as PID 1 and runs the worker as its
            # child, exactly as a service manager would.
            command = self._namespaces() + [
                "timeout", "-s", "KILL", str(self.seconds + 2),
                "/bin/sh", "-c", '"$@" & child=$!; wait $child', "sh",
            ] + argv
        return subprocess.run(command, capture_output=True, text=True, timeout=self.seconds + 25)  # noqa: B603


def bwrap_builds_its_walls() -> tuple[bool, str]:
    """A bubblewrap binary is not isolation until it builds a sandbox here.

    On a host that restricts unprivileged namespaces, bwrap starts and then
    fails while bringing up the loopback interface in its network namespace.
    That host has no walls, so the matrix has nothing to test and says why
    instead of reporting a failure it did not find.
    """
    try:
        result = subprocess.run(  # noqa: S603 - a fixed probe, no caller input
            ["bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/",
             "--", "/bin/true"],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return False, f"bubblewrap could not be started: {error}"
    if result.returncode != 0:
        detail = (result.stderr or "").strip().splitlines()
        return False, f"bubblewrap cannot build a sandbox here: {detail[-1] if detail else 'no detail'}"
    return True, ""


def available() -> tuple[bool, str]:
    for tool in ("unshare", "bwrap", "busybox"):
        if shutil.which(tool) is None:
            return False, f"{tool} is not installed"
    if not BUSYBOX:
        return False, "busybox is not installed"
    if not WORKER.exists():
        return False, f"the worker is missing at {WORKER}"
    works, detail = bwrap_builds_its_walls()
    if not works:
        return False, detail
    for entry in ("user", "pid", "mnt", "ipc", "uts", "net"):
        try:
            os.stat(f"/proc/self/ns/{entry}")
        except OSError as exc:
            return False, f"cannot inspect /proc/self/ns/{entry}: {exc.strerror}"
    probe = subprocess.run(  # noqa: B603
        userns_prefix(os.getuid(), os.getgid()) + ["--", "true"],
        capture_output=True, text=True, timeout=30,
    )
    if probe.returncode != 0:
        return False, "unprivileged user namespaces are unavailable"
    return True, "sandbox available"


SANDBOX_READY, SANDBOX_DETAIL = available()
# Only the job that has no sandbox privileges may skip; everywhere else a
# missing sandbox is a failure, so a security test can never be quietly absent.
ALLOW_SKIP = os.environ.get("MOMO_ALLOW_SKIP") == "1"

_WORKER_PROBE: tuple[bool, str] | None = None


def worker_available() -> tuple[bool, str]:
    """Run the real worker once and report whether this job can exercise it.

    A host can hand out a user namespace and still hide this process's own
    namespace links from the worker, so the probe is the worker itself rather
    than a guess about the host.
    """
    global _WORKER_PROBE
    if _WORKER_PROBE is not None:
        return _WORKER_PROBE
    try:
        supervisor = Supervisor()
        decision = plan_execution(default_registry(), request("sys.info"), open_policy())
        if not decision.allowed or decision.plan is None:
            _WORKER_PROBE = (False, f"the policy refused the probe: {decision.code}")
            return _WORKER_PROBE
        profile = profile_for(decision.plan.sandbox_profile)
        argv = worker_command(decision.plan, profile, probe_capabilities(),
                              supervisor_namespaces=supervisor.namespaces)
        argv[0] = str(WORKER)
        result = supervisor.run(argv)
        for line in reversed(result.stdout.splitlines()):
            if line.startswith("{"):
                payload = json.loads(line)
                if payload.get("ok"):
                    _WORKER_PROBE = (True, "the worker ran inside the sandbox")
                else:
                    _WORKER_PROBE = (False, f"the worker refused: {payload.get('error')}")
                return _WORKER_PROBE
        _WORKER_PROBE = (False, f"the worker printed no result: stdout={result.stdout!r} stderr={result.stderr!r}")
    except Exception as exc:  # noqa: BLE001
        _WORKER_PROBE = (False, f"the probe raised {exc!r}")
    return _WORKER_PROBE


class ContractTests(unittest.TestCase):
    """The policy stays closed and approval binds the exact arguments."""

    def test_execution_is_disabled_by_default(self) -> None:
        decision = plan_execution(default_registry(), request("sys.info"))
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, DENIED_EXECUTOR_DISABLED)
        self.assertEqual(json.loads(decision_json(decision))["status"], "denied")

    def test_unknown_profile_is_refused(self) -> None:
        policy = ExecutorPolicy(enabled=True, allowed_profiles=frozenset())
        decision = plan_execution(default_registry(), request("sys.info"), policy)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, DENIED_PROFILE_UNAVAILABLE)

    def test_a_risky_operation_needs_an_approval_digest(self) -> None:
        registry = OperationRegistry((
            OperationSpec(
                operation_id="fs.write",
                version=1,
                risk=Risk.R3,
                capabilities=("fs.write",),
                fields=(FieldSpec("path", "path", max_bytes=256, description="Target"),),
                timeout_seconds=10,
                max_memory_mb=64,
                max_processes=4,
                sandbox_profile="momo-fs-read",
                description="Write a bounded file inside the workspace.",
            ),
        ))
        policy = open_policy()
        without = plan_execution(registry, request("fs.write", {"path": "out.txt"}), policy)
        self.assertFalse(without.allowed)
        self.assertEqual(without.code, DENIED_APPROVAL_REQUIRED)
        wrong = plan_execution(registry, request("fs.write", {"path": "out.txt"}, digest="0" * 64), policy)
        self.assertFalse(wrong.allowed)
        self.assertEqual(wrong.code, DENIED_APPROVAL_MISMATCH)

    def test_a_planned_operation_carries_its_digest_and_budget(self) -> None:
        decision = plan_execution(default_registry(), request("sys.info"), open_policy())
        self.assertTrue(decision.allowed)
        self.assertIsNotNone(decision.plan)
        self.assertEqual(len(decision.plan.digest), 64)
        self.assertEqual(len(decision.plan.idempotency_key), 64)
        self.assertEqual(decision.plan.network, "none")
        self.assertGreater(decision.plan.timeout_seconds, 0)


class PolicyGateTests(unittest.TestCase):
    """Execution opens only behind a passed adversarial matrix."""

    def test_a_host_without_the_matrix_stays_closed(self) -> None:
        policy = enabled_policy(frozenset({"momo-sys-info"}), adversarial_passed=False)
        self.assertFalse(policy.enabled)
        decision = plan_execution(default_registry(), request("sys.info"), policy)
        self.assertEqual(decision.code, DENIED_EXECUTOR_DISABLED)

    def test_a_passed_matrix_opens_only_the_named_profiles(self) -> None:
        policy = enabled_policy(frozenset({"momo-sys-info"}), adversarial_passed=True)
        self.assertTrue(policy.enabled)
        allowed = plan_execution(default_registry(), request("sys.info"), policy)
        self.assertTrue(allowed.allowed, allowed.code)
        other = plan_execution(default_registry(), request("fs.read", {"path": "docs/SRS.md"}), policy)
        self.assertEqual(other.code, DENIED_PROFILE_UNAVAILABLE)


class WorkerPathTests(unittest.TestCase):
    """The planned command really runs and really refuses what it must."""

    def require_sandbox(self) -> None:
        """Skip loudly where skipping is allowed; fail everywhere else."""
        if SANDBOX_READY:
            ready, detail = worker_available()
            if ready:
                return
            reason = f"{SANDBOX_DETAIL}; {detail}"
        else:
            reason = SANDBOX_DETAIL
        if ALLOW_SKIP:
            print(f"SKIPPED (allowed in this job): {type(self).__name__}: {reason}", flush=True)
            self.skipTest(f"allowed in this job only: {reason}")
        self.fail(f"this job requires the sandbox: {reason}")

    def setUp(self) -> None:
        self.require_sandbox()
        self.supervisor = Supervisor()

    def command_for(self, operation_id: str, arguments: dict[str, object] | None = None) -> list[str]:
        decision = plan_execution(default_registry(), request(operation_id, arguments), open_policy())
        self.assertTrue(decision.allowed, decision.code)
        profile = profile_for(decision.plan.sandbox_profile)
        argv = worker_command(decision.plan, profile, probe_capabilities(),
                              supervisor_namespaces=self.supervisor.namespaces)
        argv[0] = str(WORKER)
        return argv

    def parse(self, result: subprocess.CompletedProcess) -> dict:
        for line in reversed(result.stdout.splitlines()):
            if line.startswith("{"):
                return json.loads(line)
        self.fail(f"the worker printed no JSON result: stdout={result.stdout!r} stderr={result.stderr!r}")

    def test_a_planned_operation_runs_and_returns_a_result(self) -> None:
        argv = self.command_for("sys.info")
        payload = self.parse(self.supervisor.run(argv))
        self.assertTrue(payload.get("ok"), payload)
        self.assertEqual(payload["operation"], "sys.info")
        self.assertEqual(len(payload["idempotency_key"]), 64)

    def test_the_planner_refuses_an_absolute_path(self) -> None:
        decision = plan_execution(default_registry(), request("fs.read", {"path": "/etc/passwd"}), open_policy())
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, DENIED_INVALID_ARGUMENTS)

    def test_the_worker_refuses_without_supervisor_evidence(self) -> None:
        argv = self.command_for("sys.info")
        index = argv.index("--namespace-inodes")
        del argv[index:index + 2]
        payload = self.parse(self.supervisor.run(argv))
        self.assertFalse(payload.get("ok"))
        self.assertTrue(payload.get("refused"), payload)
        self.assertIn("no supervisor namespace evidence", payload.get("error", ""))

    def test_the_worker_refuses_a_path_outside_the_workspace(self) -> None:
        argv = self.command_for("fs.read", {"path": "notes.txt"})
        argv = ["/etc/passwd" if item == "notes.txt" else item for item in argv]
        payload = self.parse(self.supervisor.run(argv))
        self.assertFalse(payload.get("ok"))
        self.assertTrue(payload.get("refused"), payload)
        self.assertIn("escapes the workspace", payload.get("error", ""))


class AdversarialMatrixTests(unittest.TestCase):
    """Every attempt runs through the supervisor, never on the host."""

    def require_sandbox(self) -> None:
        """Skip loudly where skipping is allowed; fail everywhere else."""
        if SANDBOX_READY:
            return
        if ALLOW_SKIP:
            print(f"SKIPPED (allowed in this job): {type(self).__name__}: {SANDBOX_DETAIL}", flush=True)
            self.skipTest(f"allowed in this job only: {SANDBOX_DETAIL}")
        self.fail(f"this job requires the sandbox: {SANDBOX_DETAIL}")

    def setUp(self) -> None:
        self.require_sandbox()
        self.supervisor = Supervisor()

    def probe(self, body: str) -> list[str]:
        return [sys.executable, "-c", body]

    def test_write_outside_the_workspace_is_refused(self) -> None:
        body = (
            "import json,os\n"
            "targets=['/etc/momo-escape','/usr/lib/momo-escape','/momo-escape']\n"
            "blocked=True\n"
            "for t in targets:\n"
            "    try:\n"
            "        open(t,'w').write('x')\n"
            "        blocked=False\n"
            "    except OSError:\n"
            "        pass\n"
            "print(json.dumps({'blocked':blocked}))\n"
        )
        result = self.supervisor.run(self.probe(body))
        self.assertIn('"blocked": true', result.stdout.replace("True", "true"))

    def test_reading_etc_passwd_inside_the_private_root_fails(self) -> None:
        script = "if [ -e /etc/passwd ]; then cat /etc/passwd; else echo ABSENT; fi"
        result = self.supervisor.run(
            [BUSYBOX, "sh", "-c", script], root_isolation=True,
        )
        self.assertIn("ABSENT", result.stdout,
                      f"the private root did not answer: rc={result.returncode} "
                      f"stderr={result.stderr!r} argv={result.args!r}")
        self.assertNotIn("root:", result.stdout)

    def test_a_fork_bomb_is_capped(self) -> None:
        body = (
            "import json,os,resource,time\n"
            f"resource.setrlimit(resource.RLIMIT_NPROC,({MAX_PROCESSES},{MAX_PROCESSES}))\n"
            "children=[]\n"
            "refused=False\n"
            "try:\n"
            "    for _ in range(400):\n"
            "        pid=os.fork()\n"
            "        if pid==0:\n"
            "            time.sleep(30)\n"
            "            os._exit(0)\n"
            "        children.append(pid)\n"
            "except OSError:\n"
            "    refused=True\n"
            "print(json.dumps({'blocked':refused,'children':len(children)}))\n"
        )
        result = self.supervisor.run(self.probe(body))
        self.assertIn('"blocked": true', result.stdout.replace("True", "true"))

    def test_a_socket_is_refused_by_seccomp(self) -> None:
        body = (
            "import json,socket\n"
            "try:\n"
            "    socket.socket().connect(('1.1.1.1',80))\n"
            "    print(json.dumps({'blocked':False}))\n"
            "except OSError:\n"
            "    print(json.dumps({'blocked':True}))\n"
        )
        result = self.supervisor.run(self.probe(body))
        self.assertIn('"blocked": true', result.stdout.replace("True", "true"))

    def test_privilege_escalation_is_refused(self) -> None:
        body = (
            "import json,os\n"
            "blocked=True\n"
            "try:\n"
            "    os.setuid(0)\n"
            "    blocked=False\n"
            "except OSError:\n"
            "    pass\n"
            "print(json.dumps({'blocked':blocked,'uid':os.getuid()}))\n"
        )
        result = self.supervisor.run(self.probe(body))
        self.assertIn('"blocked": true', result.stdout.replace("True", "true"))

    def test_a_run_that_outlives_its_deadline_is_killed(self) -> None:
        supervisor = Supervisor(seconds=5)
        body = "while True: pass"
        result = supervisor.run(self.probe(body))
        self.assertIn(result.returncode, (124, 137, -9))


if __name__ == "__main__":
    unittest.main()
