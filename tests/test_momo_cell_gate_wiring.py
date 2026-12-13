"""The runner refuses to start a task the gate cannot vouch for."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import intelligence.autonomy.runner as runner
from intelligence.autonomy.policy import WorkerError
from intelligence.autonomy.task_gate import plan_comment, plan_for_task

OWNER = "Mohamed2820"
REPOSITORY = "Mohamed2820/MOMO-OS"
PLAN_TIME = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)


def task():
    return {
        "task_id": 98,
        "title": "Document the runtime core",
        "brief_sha256": "a" * 64,
        "acceptance_criteria": ["the docstring names the runtime core"],
        "files_in_scope": ["intelligence/runtime/momo_runtime.py"],
    }


def plan_comment_payload(digest: str | None = None) -> dict:
    plan = plan_for_task(task())
    body = plan_comment(plan)
    if digest is not None:
        body = body.replace(plan["digest"], digest)
    return {"body": body, "created_at": PLAN_TIME.isoformat(), "user": {"login": "momo-cell[bot]"}}


def approval_payload(author: str = OWNER, minutes: int = 5, digest: str | None = None) -> dict:
    plan = plan_for_task(task())
    return {
        "body": "approved " + (digest or plan["digest"]),
        "created_at": (PLAN_TIME + timedelta(minutes=minutes)).isoformat(),
        "user": {"login": author},
    }


class GateWiringTests(unittest.TestCase):
    def open(self, comments: list[dict], folder: str):
        with patch.object(runner, "_fetch_issue_comments", return_value=comments):
            return runner._open_gated_task(
                Path(folder), task(), REPOSITORY, "token"
            )

    def test_no_plan_comment_stops_the_task(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(WorkerError):
                self.open([], folder)
            self.assertFalse((Path(folder) / ".momo-cell" / "memory" / "journal.jsonl").exists())

    def test_a_plan_without_approval_stops_the_task(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(WorkerError):
                self.open([plan_comment_payload()], folder)
            self.assertFalse((Path(folder) / ".momo-cell" / "memory" / "journal.jsonl").exists())

    def test_a_plan_with_the_owner_approval_opens_the_task(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            plan, approval, journal = self.open(
                [plan_comment_payload(), approval_payload()], folder
            )
            self.assertEqual(approval.author, OWNER)
            self.assertEqual(plan["digest"], plan_for_task(task())["digest"])
            entries = (Path(folder) / ".momo-cell" / "memory" / "journal.jsonl").read_text(
                encoding="utf-8"
            ).strip().splitlines()
            self.assertEqual(len(entries), 1)
            self.assertEqual(json.loads(entries[0])["step"], "task opened")

    def test_a_plan_comment_for_another_digest_does_not_count(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(WorkerError):
                self.open([plan_comment_payload(digest="b" * 64), approval_payload()], folder)

    def test_an_approval_from_someone_else_stops_the_task(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(WorkerError):
                self.open(
                    [plan_comment_payload(), approval_payload(author="someone-else")], folder
                )

    def test_an_approval_from_before_the_plan_stops_the_task(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(WorkerError):
                self.open(
                    [plan_comment_payload(), approval_payload(minutes=-30)], folder
                )


if __name__ == "__main__":
    unittest.main()
