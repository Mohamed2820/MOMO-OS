"""A real shell on a real pseudo terminal, with real exit codes."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intelligence.terminal.session import TerminalError, TerminalSession


class SessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.session = TerminalSession(self.root, default_timeout=10.0)
        self.addCleanup(self.session.close)

    def test_a_command_runs_and_reports_success(self) -> None:
        output = self.session.run("echo hello")
        self.assertIn("hello", output.text)
        self.assertEqual(output.exit_code, 0)
        self.assertFalse(output.timed_out)

    def test_the_exit_code_is_the_command_s_own(self) -> None:
        output = self.session.run("exit_code_probe() { return 3; }; exit_code_probe")
        self.assertEqual(output.exit_code, 3)

    def test_the_shell_starts_in_the_working_folder(self) -> None:
        output = self.session.run("pwd")
        self.assertEqual(Path(output.text.strip()).resolve(), self.root.resolve())

    def test_home_points_inside_the_folder(self) -> None:
        output = self.session.run("echo $HOME")
        self.assertEqual(Path(output.text.strip()).resolve(), self.root.resolve())

    def test_a_command_can_write_inside_the_folder(self) -> None:
        self.session.run("echo written > made.txt")
        self.assertEqual((self.root / "made.txt").read_text(encoding="utf-8").strip(), "written")

    def test_a_command_that_runs_too_long_is_stopped(self) -> None:
        output = self.session.run("sleep 30", timeout=0.5)
        self.assertTrue(output.timed_out)
        self.assertIsNone(output.exit_code)

    def test_the_terminal_is_still_usable_after_a_timeout(self) -> None:
        self.session.run("sleep 30", timeout=0.5)
        output = self.session.run("echo after", timeout=10.0)
        self.assertIn("after", output.text)
        self.assertEqual(output.exit_code, 0)

    def test_a_large_output_is_capped(self) -> None:
        session = TerminalSession(self.root, default_timeout=10.0, max_output_bytes=200)
        self.addCleanup(session.close)
        output = session.run("i=0; while [ $i -lt 200 ]; do echo 0123456789; i=$((i+1)); done")
        self.assertTrue(output.truncated)
        self.assertLessEqual(len(output.text.encode("utf-8")), 200)

    def test_the_sentinel_never_reaches_the_person(self) -> None:
        output = self.session.run("echo done")
        self.assertNotIn("MOMO:", output.text)

    def test_an_empty_command_is_refused(self) -> None:
        with self.assertRaises(TerminalError):
            self.session.run("   ")

    def test_closing_stops_the_shell(self) -> None:
        self.session.run("echo hello")
        self.assertTrue(self.session.alive)
        self.session.close()
        self.assertFalse(self.session.alive)


if __name__ == "__main__":
    unittest.main()
