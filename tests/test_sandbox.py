import tempfile
import unittest
from pathlib import Path

from intelligence.execution.executor_contract import ExecutionPlan
from intelligence.execution.operations import default_registry
from intelligence.execution.sandbox import (
    DEFAULT_PROFILES,
    DENIED_SYSCALLS,
    Capabilities,
    SandboxProfile,
    SandboxUnavailable,
    describe,
    probe_capabilities,
    profile_for,
    require_profile,
    worker_command,
)

FULL = Capabilities(user_namespaces=True, cgroup_v2=True, seccomp=True, landlock=True)
NO_USERNS = Capabilities(user_namespaces=False, cgroup_v2=True, seccomp=True)
NO_CGROUP = Capabilities(user_namespaces=True, cgroup_v2=False, seccomp=True)
NO_SECCOMP = Capabilities(user_namespaces=True, cgroup_v2=True, seccomp=False)

# What a supervisor records about itself before it unshares.
SUPERVISOR = {"user": 4026532001, "pid": 4026532002, "mount": 4026532003,
              "ipc": 4026532004, "uts": 4026532005, "net": 4026532006}


def plan(**overrides):
    registry = default_registry()
    call = registry.validate("fs.read", {"path": "docs/SRS.md", "max_bytes": 1024})
    spec = registry.get("fs.read")
    payload = {
        "request_id": "req-1",
        "operation_id": call.operation_id,
        "version": call.version,
        "risk": call.risk,
        "sandbox_profile": call.sandbox_profile,
        "arguments": call.arguments,
        "digest": call.digest,
        "idempotency_key": "a" * 64,
        "timeout_seconds": spec.timeout_seconds,
        "max_memory_mb": spec.max_memory_mb,
        "max_processes": spec.max_processes,
        "network": spec.network,
    }
    payload.update(overrides)
    return ExecutionPlan(**payload)


class FailClosedTests(unittest.TestCase):
    def test_every_missing_mechanism_refuses_the_profile(self):
        profile = profile_for("momo-fs-read")
        for capabilities in (NO_USERNS, NO_CGROUP, NO_SECCOMP):
            with self.subTest(missing=capabilities):
                with self.assertRaises(SandboxUnavailable):
                    require_profile(profile, capabilities)

    def test_full_capabilities_are_accepted(self):
        require_profile(profile_for("momo-fs-read"), FULL)

    def test_unknown_profile_is_refused(self):
        with self.assertRaises(SandboxUnavailable):
            profile_for("momo-shell")

    def test_profile_must_name_a_namespace_and_a_denied_syscall(self):
        with self.assertRaises(SandboxUnavailable):
            SandboxProfile(name="empty", namespaces=frozenset(), denied_syscalls=DENIED_SYSCALLS)
        with self.assertRaises(SandboxUnavailable):
            SandboxProfile(name="no-denies", namespaces=frozenset({"user"}), denied_syscalls=frozenset())

    def test_writable_paths_must_be_absolute_and_clean(self):
        for path in ("relative/dir", "/tmp/../etc", "~/x"):
            with self.subTest(path=path):
                with self.assertRaises(SandboxUnavailable):
                    SandboxProfile(name="w", writable_paths=(path,))

    def test_no_default_profile_writes_anywhere(self):
        for profile in DEFAULT_PROFILES:
            self.assertEqual(profile.writable_paths, (), profile.name)
            self.assertTrue(profile.read_only_root, profile.name)


class WorkerCommandTests(unittest.TestCase):
    def test_command_carries_every_budget_and_no_shell(self):
        command = worker_command(plan(), profile_for("momo-fs-read"), FULL, supervisor_namespaces=SUPERVISOR)
        self.assertEqual(command[0], "/usr/bin/momo-exec")
        self.assertIn("--read-only-root", command)
        self.assertIn("--timeout-seconds", command)
        self.assertIn("--memory-mb", command)
        self.assertIn("--max-processes", command)
        self.assertIn("--idempotency-key", command)
        self.assertIn("--arguments-sha256", command)
        self.assertIn("--deny-syscalls", command)
        self.assertNotIn("sh", command)
        self.assertNotIn("-c", command)
        joined = " ".join(command)
        for token in (";", "|", "&", "$(", "`", ">"):
            self.assertNotIn(token, joined)

    def test_denied_syscalls_cover_the_adversarial_matrix(self):
        for syscall in ("mount", "ptrace", "bpf", "socket", "fork", "clone", "execve",
                        "setuid", "capset", "open_by_handle_at", "io_uring_setup"):
            self.assertIn(syscall, DENIED_SYSCALLS, syscall)

    def test_command_refuses_when_isolation_is_unavailable(self):
        with self.assertRaises(SandboxUnavailable):
            worker_command(plan(), profile_for("momo-fs-read"), NO_SECCOMP, supervisor_namespaces=SUPERVISOR)

    def test_command_refuses_without_supervisor_evidence(self):
        with self.assertRaises(SandboxUnavailable):
            worker_command(plan(), profile_for("momo-fs-read"), FULL)

    def test_command_carries_the_supervisor_namespace_evidence(self):
        command = worker_command(plan(), profile_for("momo-fs-read"), FULL,
                                 supervisor_namespaces=SUPERVISOR)
        self.assertIn("--namespace-inodes", command)
        evidence = command[command.index("--namespace-inodes") + 1]
        self.assertIn("user=4026532001", evidence)

    def test_command_refuses_a_profile_mismatch(self):
        with self.assertRaises(SandboxUnavailable):
            worker_command(plan(sandbox_profile="momo-sys-info"), profile_for("momo-fs-read"), FULL, supervisor_namespaces=SUPERVISOR)

    def test_command_refuses_a_plan_that_wants_network(self):
        with self.assertRaises(SandboxUnavailable):
            worker_command(plan(network="loopback"), profile_for("momo-fs-read"), FULL, supervisor_namespaces=SUPERVISOR)


class CapabilityProbeTests(unittest.TestCase):
    def test_probe_reports_absent_evidence_as_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            capabilities = probe_capabilities(Path(directory))
        self.assertFalse(capabilities.cgroup_v2)
        self.assertFalse(capabilities.landlock)

    def test_describe_keeps_execution_disabled(self):
        report = describe(FULL)
        self.assertEqual(report["tool_execution"], "disabled")
        self.assertTrue(report["seccomp"])


if __name__ == "__main__":
    unittest.main()
