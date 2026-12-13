"""Publishing a plan writes the plan and nothing else, and never assumes approval."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from intelligence.autonomy.policy import WorkerError
from intelligence.autonomy.plan_publish import (
    _comment_time,
    approval_state,
    publish_plan,
)
from intelligence.autonomy.task_gate import plan_comment, plan_for_task

OWNER = "Mohamed2820"
PLAN_TIME = datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc)


def task():
    return {
        "task_id": 76,
        "brief_sha256": "a" * 64,
        "acceptance_criteria": ["the plan comment is generated, never dictated"],
        "files_in_scope": ["intelligence/runtime/momo_runtime.py"],
    }


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str, str]] = []

    def __call__(self, repository: str, number: str, body: str, token: str) -> dict:
        self.calls.append((repository, number, body, token))
        return {"body": body, "created_at": PLAN_TIME.isoformat(), "user": {"login": "momo-cell[bot]"}}


class PublishTests(unittest.TestCase):
    def test_the_comment_is_exactly_the_plan(self) -> None:
        recorder = Recorder()
        result = publish_plan(
            task(), [], repository="Mohamed2820/MOMO-OS", token="t", post=recorder,
        )
        self.assertTrue(result["posted"])
        self.assertEqual(len(recorder.calls), 1)
        self.assertEqual(recorder.calls[0][2], plan_comment(plan_for_task(task())))
        self.assertEqual(recorder.calls[0][1], "76")

    def test_an_existing_plan_comment_is_not_posted_twice(self) -> None:
        plan = plan_for_task(task())
        comments = [{"body": plan_comment(plan), "created_at": PLAN_TIME.isoformat()}]
        recorder = Recorder()
        result = publish_plan(
            task(), comments, repository="Mohamed2820/MOMO-OS", token="t", post=recorder,
        )
        self.assertFalse(result["posted"])
        self.assertEqual(recorder.calls, [])
        self.assertEqual(result["plan"]["digest"], plan["digest"])

    def test_a_comment_for_another_digest_does_not_count_as_the_plan(self) -> None:
        comments = [{"body": "MOMO CELL PLAN with digest " + "b" * 64, "created_at": PLAN_TIME.isoformat()}]
        recorder = Recorder()
        publish_plan(task(), comments, repository="o/r", token="t", post=recorder)
        self.assertEqual(len(recorder.calls), 1)

    def test_a_missing_token_is_refused_before_anything_is_posted(self) -> None:
        recorder = Recorder()
        with self.assertRaises(WorkerError):
            from intelligence.autonomy.plan_publish import post_comment

            post_comment("o/r", "76", "body", "")
        self.assertEqual(recorder.calls, [])


class ApprovalStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = plan_for_task(task())

    def test_no_comment_means_not_approved(self) -> None:
        state = approval_state(self.plan, [], owner=OWNER, posted_at=PLAN_TIME)
        self.assertFalse(state["approved"])
        self.assertTrue(state["reason"])

    def test_the_owner_comment_after_the_plan_approves(self) -> None:
        comments = [{
            "user": {"login": OWNER},
            "body": "approved " + self.plan["digest"],
            "created_at": (PLAN_TIME + timedelta(minutes=5)).isoformat(),
        }]
        state = approval_state(self.plan, comments, owner=OWNER, posted_at=PLAN_TIME)
        self.assertTrue(state["approved"])
        self.assertEqual(state["approved_by"], OWNER)

    def test_an_approval_from_before_the_plan_is_not_approved(self) -> None:
        comments = [{
            "user": {"login": OWNER},
            "body": "approved " + self.plan["digest"],
            "created_at": (PLAN_TIME - timedelta(minutes=5)).isoformat(),
        }]
        state = approval_state(self.plan, comments, owner=OWNER, posted_at=PLAN_TIME)
        self.assertFalse(state["approved"])

    def test_another_person_never_approves(self) -> None:
        comments = [{
            "user": {"login": "someone-else"},
            "body": "approved " + self.plan["digest"],
            "created_at": (PLAN_TIME + timedelta(minutes=5)).isoformat(),
        }]
        state = approval_state(self.plan, comments, owner=OWNER, posted_at=PLAN_TIME)
        self.assertFalse(state["approved"])


class CommentTimeTests(unittest.TestCase):
    def test_a_comment_without_a_timestamp_is_refused(self) -> None:
        with self.assertRaises(WorkerError):
            _comment_time({})

    def test_a_naive_timestamp_is_read_as_utc(self) -> None:
        moment = _comment_time({"created_at": "2026-12-14T00:00:00"})
        self.assertEqual(moment.tzinfo, timezone.utc)


if __name__ == "__main__":
    unittest.main()
