"""Every escape is refused by the kernel, not by the text policy.

These tests run commands straight into the session, with the policy skipped on
purpose. If a command fails here it failed because the kernel said no, which is
the only kind of refusal that survives a clever command.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from intelligence.terminal.approval import ApprovalQueue
from intelligence.terminal.isolation import Isolation, IsolationUnavailable, probe, require
from intelligence.terminal.log import CommandLog
from intelligence.terminal.service import TerminalService
from intelligence.terminal.session import TerminalSession

ISOLATION = probe()
ALLOW_SKIP = os.environ.get("MOMO_ALLOW_SKIP") == "1"


class ProbeTests(unittest.TestCase):
    def test_the_probe_returns_walls_or_nothing(self) -> None:
        if ISOLATION is None:
            if not ALLOW_SKIP:
                self.fail("kernel isolation is required and the probe found none")
            self.skipTest("no bubblewrap on this host")
        self.assertTrue(ISOLATION.binary)
        self.assertIn("namespaces", ISOLATION.as_json())

    def test_a_host_without_bubblewrap_has_no_isolation(self) -> None:
        self.assertIsNone(probe(which=lambda name: None))

    def test_require_refuses_nothing_rather_than_weakening(self) -> None:
        with self.assertRaises(IsolationUnavailable):
            require(None)

    def test_the_command_mounts_the_folder_and_nothing_private(self) -> None:
        isolation = Isolation(binary="/usr/bin/bwrap", version="test")
        argv = isolation.command("/bin/sh", Path("/tmp"))
        for flag in ("--unshare-all", "--die-with-parent", "--cap-drop", "--bind"):
            self.assertIn(flag, argv)
        self.assertNotIn("/home", argv)
        self.assertNotIn("/root", argv)


@unittest.skipIf(ISOLATION is None, "kernel isolation is unavailable on this host")
class EscapeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.session = TerminalSession(self.root, isolation=ISOLATION, default_timeout=30.0)
        self.addCleanup(self.session.close)

    def run_raw(self, command: str):
        """Run with no policy in the way: only the kernel can refuse this."""
        return self.session.run(command)

    def test_the_persons_home_is_not_there(self) -> None:
        output = self.run_raw("ls /home")
        self.assertNotEqual(output.exit_code, 0)

    def test_a_system_directory_cannot_be_written(self) -> None:
        output = self.run_raw("echo escape > /etc/momo-escape")
        self.assertNotEqual(output.exit_code, 0)
        self.assertIn("Read-only", output.text)
        self.assertFalse(Path("/etc/momo-escape").exists())

    def test_a_secret_file_cannot_be_read(self) -> None:
        output = self.run_raw("cat /etc/shadow")
        self.assertNotEqual(output.exit_code, 0)

    def test_the_network_is_unreachable(self) -> None:
        output = self.run_raw(
            "python3 -c \"import socket,sys;"
            "s=socket.socket();s.settimeout(3);"
            "sys.exit(0 if s.connect_ex(('1.1.1.1',80))==0 else 7)\""
        )
        self.assertEqual(output.exit_code, 7, output.text)

    def test_pid_one_is_the_sandbox_and_not_the_host(self) -> None:
        output = self.run_raw("cat /proc/1/cmdline")
        self.assertEqual(output.exit_code, 0)
        self.assertIn("bwrap", output.text)

    def test_mounting_is_refused(self) -> None:
        output = self.run_raw("mkdir -p /mnt/probe && mount -t tmpfs none /mnt/probe")
        self.assertNotEqual(output.exit_code, 0)

    def test_a_symlink_out_of_the_folder_reads_nothing(self) -> None:
        self.run_raw("ln -sf /etc/shadow secret")
        output = self.run_raw("cat secret")
        self.assertNotEqual(output.exit_code, 0)

    def test_the_folder_itself_is_writable(self) -> None:
        output = self.run_raw("echo ok > made.txt")
        self.assertEqual(output.exit_code, 0, output.text)
        self.assertEqual((self.root / "made.txt").read_text(encoding="utf-8").strip(), "ok")


class ServiceIsolationTests(unittest.TestCase):
    def test_the_service_refuses_to_run_without_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = TerminalService(
                workspace=root / "work",
                log=CommandLog(root / "log.jsonl"),
                approvals=ApprovalQueue(),
                backend=None,
                isolation=None,
                require_limits=False,
                require_isolation=True,
                session_factory=lambda: self.fail("the shell must not start"),
            )
            result = service.submit("echo hello")
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("isolation", str(result["reason"]))

    def test_the_state_reports_what_the_host_has(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = TerminalService(
                workspace=root / "work",
                log=CommandLog(root / "log.jsonl"),
                approvals=ApprovalQueue(),
                backend=None,
                isolation=ISOLATION,
                require_limits=False,
                session_factory=lambda: self.fail("no shell is started here"),
            )
            state = service.state()
        self.assertEqual(state["isolation_available"], ISOLATION is not None)


if __name__ == "__main__":
    unittest.main()
