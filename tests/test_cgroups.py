"""Limits count only when the kernel enforces them."""
from __future__ import annotations

import os
import sys
import unittest

from intelligence.execution.cgroups import (
    CgroupBackend,
    CgroupLimits,
    CgroupRunner,
    CgroupUnavailable,
    detect,
)
from intelligence.execution.executor_contract import ExecutionPlan
from intelligence.execution.launch import prepare
from intelligence.execution.launch import run as launch_run
from intelligence.execution.operations import default_registry
from intelligence.execution.sandbox import (
    Capabilities,
    SandboxUnavailable,
    profile_for,
    worker_command,
)

BACKEND, DETAIL = detect()
ALLOW_SKIP = os.environ.get("MOMO_ALLOW_SKIP") == "1"


FULL = Capabilities(user_namespaces=True, cgroup_v2=True, seccomp=True, landlock=True)
SUPERVISOR = {"user": 4026532001, "pid": 4026532002, "mount": 4026532003,
              "ipc": 4026532004, "uts": 4026532005, "net": 4026532006}


def limits(memory_mb: int = 64, processes: int = 8) -> CgroupLimits:
    return CgroupLimits(memory_max_bytes=memory_mb * 1024 * 1024, pids_max=processes)


def plan(**overrides) -> ExecutionPlan:
    registry = default_registry()
    call = registry.validate("fs.read", {"path": "docs/SRS.md", "max_bytes": 1024})
    spec = registry.get("fs.read")
    payload = {
        "request_id": "req-cgroup",
        "operation_id": call.operation_id,
        "version": call.version,
        "risk": call.risk,
        "sandbox_profile": call.sandbox_profile,
        "arguments": call.arguments,
        "digest": call.digest,
        "idempotency_key": "b" * 64,
        "timeout_seconds": spec.timeout_seconds,
        "max_memory_mb": spec.max_memory_mb,
        "max_processes": spec.max_processes,
        "network": spec.network,
    }
    payload.update(overrides)
    return ExecutionPlan(**payload)


class ContractTests(unittest.TestCase):
    def test_limits_come_from_the_plan(self) -> None:
        class Plan:
            max_memory_mb = 64
            max_processes = 8

        built = CgroupLimits.from_plan(Plan())
        self.assertEqual(built.memory_max_bytes, 64 * 1024 * 1024)
        self.assertEqual(built.pids_max, 8)

    def test_a_plan_without_budgets_is_refused(self) -> None:
        class Plan:
            max_memory_mb = 0
            max_processes = 0

        with self.assertRaises(CgroupUnavailable):
            CgroupLimits.from_plan(Plan())

    def test_a_limit_below_one_mib_is_refused(self) -> None:
        with self.assertRaises(CgroupUnavailable):
            CgroupLimits(memory_max_bytes=1024, pids_max=4)

    def test_no_backend_means_no_run(self) -> None:
        with self.assertRaises(CgroupUnavailable):
            CgroupRunner(None, limits())

    def test_an_unknown_backend_is_refused(self) -> None:
        with self.assertRaises(CgroupUnavailable):
            CgroupRunner(CgroupBackend("magic", "none"), limits())

    def test_detection_explains_itself_when_it_finds_nothing(self) -> None:
        backend, detail = detect()
        if backend is None:
            self.assertTrue(detail)
        else:
            self.assertIn(backend.kind, {"direct", "systemd"})
            self.assertTrue(detail)


class EnforcementTests(unittest.TestCase):
    def require_backend(self) -> CgroupRunner:
        if BACKEND is None:
            if ALLOW_SKIP:
                print(f"SKIPPED (allowed in this job): {type(self).__name__}: {DETAIL}", flush=True)
                self.skipTest(f"allowed in this job only: {DETAIL}")
            self.fail(f"this job must enforce cgroup limits: {DETAIL}")
        return CgroupRunner(BACKEND, limits())

    def test_the_memory_limit_kills_an_allocation_that_exceeds_it(self) -> None:
        runner = self.require_backend()
        script = "data = bytearray(256 * 1024 * 1024); print('allocated', len(data))"
        result = runner.run([sys.executable, "-c", script], timeout=60)
        self.assertNotIn("allocated", result.stdout)
        self.assertNotEqual(result.returncode, 0)

    def test_the_process_limit_refuses_extra_children(self) -> None:
        runner = self.require_backend()
        script = (
            "import json, os, time\n"
            "children = []\n"
            "refused = False\n"
            "try:\n"
            "    for _ in range(64):\n"
            "        pid = os.fork()\n"
            "        if pid == 0:\n"
            "            time.sleep(5)\n"
            "            os._exit(0)\n"
            "        children.append(pid)\n"
            "except OSError:\n"
            "    refused = True\n"
            "print(json.dumps({'refused': refused, 'children': len(children)}))\n"
            "for pid in children:\n"
            "    os.kill(pid, 9)\n"
        )
        result = runner.run([sys.executable, "-c", script], timeout=60)
        self.assertIn('"refused": true', result.stdout.replace("True", "true"))

    def test_a_command_that_fits_runs_normally(self) -> None:
        runner = self.require_backend()
        result = runner.run([sys.executable, "-c", "print('ok')"], timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok", result.stdout)


class LaunchCompositionTests(unittest.TestCase):
    """The plan's budgets reach the enforced run, or the run does not happen."""

    def test_the_prepared_command_is_the_sandbox_command(self) -> None:
        prepared = prepare(
            plan(), profile_for("momo-fs-read"), FULL,
            supervisor_namespaces=SUPERVISOR,
            probe=lambda root: (CgroupBackend("systemd", "probed"), "probed"),
        )
        self.assertEqual(
            list(prepared.argv),
            worker_command(plan(), profile_for("momo-fs-read"), FULL,
                           supervisor_namespaces=SUPERVISOR),
        )

    def test_the_limits_come_from_the_plan(self) -> None:
        built = plan(max_memory_mb=96, max_processes=5)
        prepared = prepare(
            built, profile_for("momo-fs-read"), FULL,
            supervisor_namespaces=SUPERVISOR,
            probe=lambda root: (CgroupBackend("direct", "probed"), "probed"),
        )
        self.assertEqual(prepared.limits.memory_max_bytes, 96 * 1024 * 1024)
        self.assertEqual(prepared.limits.pids_max, 5)

    def test_a_host_without_a_backend_refuses_the_run(self) -> None:
        with self.assertRaises(CgroupUnavailable) as caught:
            prepare(
                plan(), profile_for("momo-fs-read"), FULL,
                supervisor_namespaces=SUPERVISOR,
                probe=lambda root: (None, "no backend on this host"),
            )
        self.assertIn("no backend on this host", str(caught.exception))

    def test_the_sandbox_is_checked_before_the_cgroups(self) -> None:
        without_seccomp = Capabilities(user_namespaces=True, cgroup_v2=True, seccomp=False)
        with self.assertRaises(SandboxUnavailable):
            prepare(
                plan(), profile_for("momo-fs-read"), without_seccomp,
                supervisor_namespaces=SUPERVISOR,
                probe=lambda root: (CgroupBackend("direct", "probed"), "probed"),
            )

    def test_a_plan_without_a_budget_is_refused_before_a_cgroup_exists(self) -> None:
        with self.assertRaises(CgroupUnavailable):
            prepare(
                plan(max_memory_mb=0), profile_for("momo-fs-read"), FULL,
                supervisor_namespaces=SUPERVISOR,
                probe=lambda root: (CgroupBackend("direct", "probed"), "probed"),
            )

    def test_the_report_names_the_backend_that_will_enforce(self) -> None:
        prepared = prepare(
            plan(), profile_for("momo-fs-read"), FULL,
            supervisor_namespaces=SUPERVISOR,
            probe=lambda root: (CgroupBackend("systemd", "systemd-run works"), "systemd-run works"),
        )
        report = prepared.describe()
        self.assertEqual(report["cgroup_backend"], "systemd")
        self.assertEqual(report["argv0"], "/usr/bin/momo-exec")
        self.assertGreater(report["memory_max_bytes"], 0)

    def test_the_launch_really_applies_the_limit(self) -> None:
        if BACKEND is None:
            if ALLOW_SKIP:
                print(f"SKIPPED (allowed in this job): {type(self).__name__}: {DETAIL}", flush=True)
                self.skipTest(f"allowed in this job only: {DETAIL}")
            self.fail(f"this job must enforce cgroup limits: {DETAIL}")
        prepared = prepare(
            plan(max_memory_mb=64, max_processes=8),
            profile_for("momo-fs-read"), FULL,
            supervisor_namespaces=SUPERVISOR,
            probe=lambda root: (BACKEND, DETAIL),
        )
        # The worker binary is the product path; here the same composition is
        # exercised with an interpreter so the limit itself is what is measured.
        prepared = type(prepared)(
            argv=(sys.executable, "-c", "d = bytearray(256 * 1024 * 1024); print('allocated')"),
            limits=prepared.limits,
            backend=prepared.backend,
        )
        result = launch_run(prepared, timeout=60)
        self.assertNotIn("allocated", result.stdout)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
