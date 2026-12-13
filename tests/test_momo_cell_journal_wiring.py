"""The task journal has to survive the run, or it is not evidence."""
from __future__ import annotations

import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "momo-autonomous-engine.yml"
RUNNER = REPO_ROOT / "intelligence" / "autonomy" / "runner.py"
JOURNAL = ".momo-cell/memory/journal.jsonl"


class JournalWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.workflow = WORKFLOW.read_text(encoding="utf-8")
        self.runner = RUNNER.read_text(encoding="utf-8")

    def test_the_runner_writes_the_journal_the_workflow_expects(self) -> None:
        self.assertIn('"journal.jsonl"', self.runner)
        self.assertIn(JOURNAL, self.workflow)

    def test_the_candidate_commit_carries_the_journal(self) -> None:
        commit_step = self.workflow.split("Commit and publish the candidate branch", 1)[1]
        commit_step = commit_step.split("- name:", 1)[0]
        self.assertIn(f"git add -- {JOURNAL}", commit_step)

    def test_the_journal_is_uploaded_even_when_the_cycle_fails(self) -> None:
        self.assertIn("Upload the task journal", self.workflow)
        upload = self.workflow.split("Upload the task journal", 1)[1]
        upload = upload.split("- name:", 1)[0]
        self.assertIn("if: always()", upload)
        self.assertIn(JOURNAL, upload)

    def test_the_journal_path_is_not_written_outside_the_memory_folder(self) -> None:
        for line in self.workflow.splitlines():
            if "journal.jsonl" in line:
                self.assertIn(".momo-cell/memory/", line)


if __name__ == "__main__":
    unittest.main()
