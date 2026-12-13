import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from intelligence.execution.step_journal import StepExecutionJournal, StepExecutionStatus
from intelligence.runtime.momo_runtime import Risk
from intelligence.runtime.task_store import TaskStore

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "board/momo/rootfs-overlay"
RUNTIME_SOURCE = ROOT / "intelligence/runtime"
RUNTIME_TARGET = OVERLAY / "usr/lib/momo/intelligence/runtime"
BIN = OVERLAY / "usr/bin"


SYNC = ROOT / "tools/sync_overlay.py"
RUNTIME_MODULES = (
    "momo_runtime.py",
    "task_store.py",
    "device_inventory.py",
    "persistent_permission_broker.py",
    "task_coordinator.py",
    "orchestrator.py",
    "approval_store.py",
    "execution_gate.py",
)


def _sync(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SYNC), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=120,
    )


class RuntimeOverlayIntegrationTests(unittest.TestCase):
    def test_overlay_mirror_is_not_tracked(self):
        """The image mirror is generated, so git must not carry a second copy."""
        tracked = subprocess.run(
            ["git", "ls-files", "board/momo/rootfs-overlay/usr/lib/momo/intelligence"],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        if tracked.returncode != 0:
            self.skipTest("git is unavailable in this environment")
        self.assertEqual(tracked.stdout.strip(), "")

    def test_sync_regenerates_the_mirror_from_source(self):
        written = _sync("--write")
        self.assertEqual(written.returncode, 0, written.stderr)
        checked = _sync("--check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        for name in RUNTIME_MODULES:
            with self.subTest(module=name):
                self.assertEqual(
                    (RUNTIME_SOURCE / name).read_text(encoding="utf-8"),
                    (RUNTIME_TARGET / name).read_text(encoding="utf-8"),
                )

    def test_python_overlay_commands_compile(self):
        for name in ("momo-task", "momo-device", "momo-permissions"):
            with self.subTest(command=name):
                source = (BIN / name).read_text(encoding="utf-8")
                compile(source, str(BIN / name), "exec")

    def test_momoctl_shell_syntax_is_valid(self):
        result = subprocess.run(
            ["sh", "-n", str(BIN / "momoctl")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_device_command_emits_conservative_json(self):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)
        result = subprocess.run(
            [sys.executable, str(BIN / "momo-device")],
            env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertIn("architecture", payload["identity"])
        self.assertEqual(payload["profile_status"], "not_found")
        self.assertTrue(all(
            capability["status"] == "unknown"
            for capability in payload["capabilities"].values()
        ))

    def test_task_recovery_command_quarantines_interrupted_steps(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "tasks.sqlite3"
            store = TaskStore(database)
            task = store.create_task("Recover interrupted step", Risk.R1)
            journal = StepExecutionJournal(database)
            journal.register_step(
                task.task_id, "inspect", Risk.R1, "test:recover:inspect"
            )
            journal.start_step(task.task_id, "inspect")

            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT)
            env["MOMO_TASK_DB"] = str(database)
            recovered = subprocess.run(
                [sys.executable, str(BIN / "momo-task"), "recover"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            payload = json.loads(recovered.stdout)
            self.assertEqual(payload["recovered_count"], 1)
            self.assertEqual(payload["steps"][0]["status"], "needs_review")
            self.assertEqual(
                journal.get_step(task.task_id, "inspect").status,
                StepExecutionStatus.NEEDS_REVIEW,
            )

            repeated = subprocess.run(
                [sys.executable, str(BIN / "momo-task"), "recover"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(repeated.returncode, 0, repeated.stderr)
            self.assertEqual(json.loads(repeated.stdout)["recovered_count"], 0)

    def test_boot_check_invokes_recovery_before_readiness(self):
        source = (BIN / "momoctl").read_text(encoding="utf-8")
        self.assertIn("/usr/bin/momo-task recover", source)

    def test_permission_cli_initializes_and_reads_isolated_database(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "permissions.sqlite3"
            env = os.environ.copy()
            env["PYTHONPATH"] = str(ROOT)
            env["MOMO_PERMISSION_DB"] = str(database)
            doctor = subprocess.run(
                [sys.executable, str(BIN / "momo-permissions"), "doctor"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(doctor.returncode, 0, doctor.stderr)
            self.assertTrue(database.is_file())

            audit = subprocess.run(
                [sys.executable, str(BIN / "momo-permissions"), "audit"],
                env=env, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(audit.returncode, 0, audit.stderr)
            self.assertEqual(json.loads(audit.stdout), [])


if __name__ == "__main__":
    unittest.main()
