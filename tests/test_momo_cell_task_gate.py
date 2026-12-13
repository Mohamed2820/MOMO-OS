"""The whole-task gate refuses everything it cannot prove."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from intelligence.autonomy.policy import WorkerError
from intelligence.autonomy.task_gate import (
    APPROVAL_LABEL,
    TaskJournal,
    approval_from_comments,
    approval_from_labels,
    open_task,
    plan_comment,
    plan_digest,
    plan_for_task,
    require_approval,
)

OWNER = "Mohamed2820"
PLAN_TIME = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)


def task(**overrides):
    base = {
        "task_id": 76,
        "brief_sha256": "a" * 64,
        "acceptance_criteria": ["the gate refuses an unapproved plan"],
        "files_in_scope": ["intelligence/runtime/momo_runtime.py"],
    }
    base.update(overrides)
    return base


def comment(login, body, when):
    return {"user": {"login": login}, "body": body, "created_at": when.isoformat()}


def label(login, when, name=APPROVAL_LABEL):
    return {"name": name, "applied_by": {"login": login}, "applied_at": when.isoformat()}


class PlanTests(unittest.TestCase):
    def test_the_same_task_always_produces_the_same_digest(self) -> None:
        first = plan_for_task(task())
        second = plan_for_task(task())
        self.assertEqual(first["digest"], second["digest"])
        self.assertEqual(first["digest"], plan_digest(first))

    def test_the_plan_refuses_a_prohibited_path(self) -> None:
        with self.assertRaises(WorkerError):
            plan_for_task(task(files_in_scope=[".github/workflows/validation.yml"]))
        with self.assertRaises(WorkerError):
            plan_for_task(task(files_in_scope=["intelligence/autonomy/task_gate.py"]))
        with self.assertRaises(WorkerError):
            plan_for_task(task(files_in_scope=["intelligence/autonomy/runner.py"]))

    def test_the_plan_refuses_a_scope_it_cannot_bound(self) -> None:
        with self.assertRaises(WorkerError):
            plan_for_task(task(files_in_scope=[]))
        with self.assertRaises(WorkerError):
            plan_for_task(task(files_in_scope=["tests/x%d.py" % index for index in range(9)]))

    def test_changing_the_scope_changes_the_digest(self) -> None:
        one = plan_for_task(task())
        two = plan_for_task(task(files_in_scope=["intelligence/execution/sandbox.py"]))
        self.assertNotEqual(one["digest"], two["digest"])

    def test_the_comment_carries_the_digest_a_human_must_echo(self) -> None:
        plan = plan_for_task(task())
        body = plan_comment(plan)
        self.assertIn(plan["digest"], body)
        self.assertIn("MOMO CELL PLAN", body)
        self.assertIn("intelligence/runtime/momo_runtime.py", body)


class ApprovalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = plan_for_task(task())

    def test_the_owner_approval_carries(self) -> None:
        approval = require_approval(
            self.plan,
            comments=[comment(OWNER, "approved " + self.plan["digest"], PLAN_TIME + timedelta(minutes=5))],
            labels=[],
            owner=OWNER,
            plan_created_at=PLAN_TIME,
        )
        self.assertEqual(approval.digest, self.plan["digest"])
        self.assertEqual(approval.source, "comment")

    def test_another_person_cannot_approve(self) -> None:
        self.assertIsNone(
            approval_from_comments(
                [comment("someone-else", "approved " + self.plan["digest"], PLAN_TIME + timedelta(minutes=5))],
                plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
            )
        )

    def test_an_approval_for_another_digest_does_not_carry(self) -> None:
        self.assertIsNone(
            approval_from_comments(
                [comment(OWNER, "approved " + "b" * 64, PLAN_TIME + timedelta(minutes=5))],
                plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
            )
        )

    def test_an_approval_from_before_the_plan_is_not_inherited(self) -> None:
        self.assertIsNone(
            approval_from_comments(
                [comment(OWNER, "approved " + self.plan["digest"], PLAN_TIME - timedelta(hours=1))],
                plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
            )
        )

    def test_a_digest_without_an_explicit_word_is_not_an_approval(self) -> None:
        self.assertIsNone(
            approval_from_comments(
                [comment(OWNER, "here is the digest " + self.plan["digest"], PLAN_TIME + timedelta(minutes=5))],
                plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
            )
        )

    def test_the_label_counts_only_when_the_owner_applied_it(self) -> None:
        good = approval_from_labels(
            [label(OWNER, PLAN_TIME + timedelta(minutes=5))],
            plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
        )
        self.assertIsNotNone(good)
        self.assertEqual(good.source, "label")
        self.assertIsNone(
            approval_from_labels(
                [label("someone-else", PLAN_TIME + timedelta(minutes=5))],
                plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
            )
        )
        self.assertIsNone(
            approval_from_labels(
                [{"name": APPROVAL_LABEL}],
                plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
            )
        )
        self.assertIsNone(
            approval_from_labels(
                [label(OWNER, PLAN_TIME - timedelta(minutes=5))],
                plan=self.plan, owner=OWNER, plan_created_at=PLAN_TIME,
            )
        )

    def test_an_approval_does_not_cover_a_plan_that_changed_after_it(self) -> None:
        approved = [comment(OWNER, "approved " + self.plan["digest"], PLAN_TIME + timedelta(minutes=5))]
        wider = plan_for_task(task(files_in_scope=[
            "intelligence/runtime/momo_runtime.py",
            "intelligence/execution/sandbox.py",
        ]))
        with self.assertRaises(WorkerError):
            require_approval(wider, comments=approved, labels=[], owner=OWNER, plan_created_at=PLAN_TIME)

    def test_no_approval_at_all_is_a_refusal(self) -> None:
        with self.assertRaises(WorkerError):
            require_approval(self.plan, comments=[], labels=[], owner=OWNER, plan_created_at=PLAN_TIME)


class JournalTests(unittest.TestCase):
    def test_entries_chain_and_a_corrupt_line_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "journal.jsonl"
            journal = TaskJournal(path)
            first = journal.record("plan posted", digest="d" * 64)
            second = journal.record("approval verified", digest="d" * 64)
            self.assertEqual(second["prev"], first["entry_digest"])
            reopened = TaskJournal(path)
            third = reopened.record("patch produced", digest="d" * 64)
            self.assertEqual(third["prev"], second["entry_digest"])
            path.write_text(path.read_text(encoding="utf-8") + "not json\n", encoding="utf-8")
            with self.assertRaises(WorkerError):
                TaskJournal(path)

    def test_a_journal_needs_a_path(self) -> None:
        with self.assertRaises(WorkerError):
            TaskJournal("")


class OpenTaskTests(unittest.TestCase):
    def test_an_approved_task_opens_and_is_journalled(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "journal.jsonl"
            plan = plan_for_task(task())
            plan, approval, journal = open_task(
                task(),
                comments=[comment(OWNER, "approved " + plan["digest"], PLAN_TIME + timedelta(minutes=5))],
                labels=[],
                owner=OWNER,
                plan_created_at=PLAN_TIME,
                journal_path=path,
            )
            self.assertEqual(approval.author, OWNER)
            lines = path.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(lines), 1)
            entry = json.loads(lines[0])
            self.assertEqual(entry["step"], "task opened")
            self.assertEqual(entry["digest"], plan["digest"])

    def test_an_unapproved_task_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "journal.jsonl"
            with self.assertRaises(WorkerError):
                open_task(
                    task(), comments=[], labels=[], owner=OWNER,
                    plan_created_at=PLAN_TIME, journal_path=path,
                )
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
