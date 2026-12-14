"""The service classifies, asks, runs and logs, in that order and no other."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intelligence.terminal.approval import ApprovalQueue
from intelligence.terminal.log import CommandLog
from intelligence.terminal.service import TerminalService
from intelligence.terminal.session import Output


class FakeSession:
    """Stands in for the shell: records what it was asked to run."""

    def __init__(self) -> None:
        self.commands: list[str] = []
        self.alive = True

    def run(self, command: str, timeout: float | None = None) -> Output:
        self.commands.append(command)
        return Output(text=f"ran {command}", exit_code=0, truncated=False,
                      timed_out=False, duration_ms=1)

    def close(self) -> None:
        self.alive = False


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        self.workspace = root / "work"
        self.workspace.mkdir()
        self.session = FakeSession()
        self.service = TerminalService(
            workspace=self.workspace,
            log=CommandLog(root / "terminal.log"),
            approvals=ApprovalQueue(),
            session_factory=lambda: self.session,
            require_limits=False,
            # These tests are about the order of classify, ask, run and log, so
            # they say what they need: no limits and no walls. The walls have
            # their own tests in test_terminal_isolation.py.
            isolation=None,
            require_isolation=False,
        )

    def test_an_allowed_command_runs_and_is_logged(self) -> None:
        result = self.service.submit("echo hello")
        self.assertEqual(result["status"], "ran")
        self.assertEqual(self.session.commands, ["echo hello"])
        entry = self.service.recent(1)[0]
        self.assertEqual(entry["command"], "echo hello")
        self.assertTrue(entry["ran"])
        self.assertEqual(entry["exit_code"], 0)

    def test_a_refused_command_never_reaches_the_shell(self) -> None:
        result = self.service.submit("sudo rm -rf /")
        self.assertEqual(result["status"], "refused")
        self.assertEqual(self.session.commands, [])
        self.assertFalse(self.service.recent(1)[0]["ran"])

    def test_a_network_command_waits_and_does_not_run(self) -> None:
        result = self.service.submit("curl https://example.com")
        self.assertEqual(result["status"], "approval")
        self.assertEqual(self.session.commands, [])
        self.assertEqual(len(self.service.approvals.pending()), 1)
        self.assertEqual(self.service.recent(1)[0]["decision"], "approval")

    def test_approving_runs_the_stored_command(self) -> None:
        result = self.service.submit("curl https://example.com")
        approval_id = str(result["approval_id"])
        approved = self.service.approve(approval_id)
        self.assertEqual(approved["status"], "ran")
        self.assertEqual(self.session.commands, ["curl https://example.com"])
        self.assertEqual(self.service.approvals.pending(), [])

    def test_denying_runs_nothing(self) -> None:
        result = self.service.submit("wget http://example.com/x")
        denied = self.service.deny(str(result["approval_id"]))
        self.assertEqual(denied["status"], "denied")
        self.assertEqual(self.session.commands, [])
        self.assertEqual(self.service.recent(1)[0]["decision"], "denied")

    def test_an_unknown_approval_runs_nothing(self) -> None:
        result = self.service.approve("appr-does-not-exist")
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.session.commands, [])

    def test_an_approval_cannot_be_used_twice(self) -> None:
        result = self.service.submit("curl https://example.com")
        approval_id = str(result["approval_id"])
        self.service.approve(approval_id)
        again = self.service.approve(approval_id)
        self.assertEqual(again["status"], "unknown")
        self.assertEqual(len(self.session.commands), 1)

    def test_the_service_refuses_to_run_without_limits(self) -> None:
        service = TerminalService(
            workspace=self.workspace,
            log=CommandLog(Path(self._temp.name) / "no-limits.log"),
            approvals=ApprovalQueue(),
            session_factory=lambda: self.session,
            backend=None,
            require_limits=True,
            isolation=None,
            require_isolation=False,
        )
        result = service.submit("echo hello")
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("limits", str(result["reason"]))
        self.assertEqual(self.session.commands, [])

    def test_the_state_reports_limits_and_the_folder(self) -> None:
        state = self.service.state()
        self.assertEqual(Path(str(state["workspace"])).resolve(), self.workspace.resolve())
        self.assertIn("memory_bytes", state["limits"])
        self.assertIn("pending", state)

    def test_the_log_is_bounded_and_newest_first(self) -> None:
        for index in range(5):
            self.service.submit(f"echo {index}")
        entries = self.service.recent(3)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0]["command"], "echo 4")


if __name__ == "__main__":
    unittest.main()
