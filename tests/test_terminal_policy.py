"""A command is decided before any shell sees it."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intelligence.terminal.policy import ALLOW, APPROVAL, REFUSE, classify


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "notes.txt").write_text("hello", encoding="utf-8")

    def decision(self, command: str) -> str:
        return classify(command, self.root).decision

    def test_work_inside_the_folder_runs(self) -> None:
        for command in ("ls -la", "cat notes.txt", "echo hi > out.txt", "mkdir work",
                        "grep -r hi .", "sleep 1; echo ok", "echo $HOME"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(command), ALLOW)

    def test_the_network_needs_a_person(self) -> None:
        for command in ("curl https://example.com", "wget http://example.com/x",
                        "ssh host", "pip install x", "git push origin main",
                        "git clone https://example.com/r.git"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(command), APPROVAL)

    def test_local_git_subcommands_run(self) -> None:
        for command in ("git status", "git log --oneline", "git diff"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(command), ALLOW)

    def test_anything_outside_the_folder_needs_a_person(self) -> None:
        for command in ("cat /etc/passwd", "cd ..", "ls ../../", "echo x > /tmp/out",
                        "cp notes.txt /etc/notes.txt", "ls ~/.."):
            with self.subTest(command=command):
                self.assertEqual(self.decision(command), APPROVAL)

    def test_changing_the_machine_is_refused_outright(self) -> None:
        for command in ("sudo ls", "su -", "mount /dev/sda1 /mnt", "mkfs.ext4 /dev/sda1",
                        "dd if=/dev/zero of=/dev/sda", "shutdown -h now", "reboot",
                        "systemctl stop ssh", "passwd root"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(command), REFUSE)

    def test_removing_the_whole_folder_is_refused(self) -> None:
        for command in ("rm -rf /", "rm -rf ~", "rm -rf .", "rm -r *"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(command), REFUSE)

    def test_a_removal_inside_the_folder_runs(self) -> None:
        self.assertEqual(self.decision("rm -f notes.txt"), ALLOW)

    def test_an_interpreter_is_read_through(self) -> None:
        self.assertEqual(self.decision('python3 -c "print(1)"'), ALLOW)
        self.assertEqual(self.decision('python3 -c "import os; os.system(\'curl x\')"'), APPROVAL)
        self.assertEqual(self.decision('sh -c "sudo ls"'), REFUSE)

    def test_an_interpreter_without_a_script_needs_a_person(self) -> None:
        for command in ("python3", "bash", "node"):
            with self.subTest(command=command):
                self.assertEqual(self.decision(command), APPROVAL)

    def test_an_unreadable_command_is_an_approval_and_not_a_run(self) -> None:
        self.assertEqual(self.decision('echo "unclosed'), APPROVAL)

    def test_nothing_and_control_characters_are_refused(self) -> None:
        self.assertEqual(self.decision(""), REFUSE)
        self.assertEqual(self.decision("   "), REFUSE)
        self.assertEqual(self.decision("ls\x00"), REFUSE)

    def test_a_very_long_command_is_refused(self) -> None:
        self.assertEqual(self.decision("echo " + "a" * 5000), REFUSE)

    def test_the_reason_says_why(self) -> None:
        verdict = classify("curl https://example.com", self.root)
        self.assertIn("network", verdict.reason)
        self.assertEqual(verdict.category, "network")
        self.assertFalse(verdict.runs)
        self.assertTrue(verdict.needs_approval)


if __name__ == "__main__":
    unittest.main()
