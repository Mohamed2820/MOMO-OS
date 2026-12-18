# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Publish a MOMO CELL plan on its Issue and report whether it is approved.

The comment this module posts is built from the plan alone. Nothing a model
wrote reaches the Issue through this path, and the only permission it needs is
`issues: write` on the job that publishes.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from intelligence.autonomy.policy import WorkerError
from intelligence.autonomy.task_assignment import parse_task_issue
from intelligence.autonomy.task_gate import (
    PLAN_MARKER,
    plan_comment,
    plan_for_task,
    require_approval,
)

API_URL = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
MAX_RESPONSE_BYTES = 400_000


def _request(method: str, path: str, token: str, payload: dict | None = None) -> Any:
    if not token:
        raise WorkerError("GITHUB_TOKEN is unavailable; the Issue cannot be read or written.")
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        API_URL + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read(MAX_RESPONSE_BYTES).decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise WorkerError(f"GitHub {method} {path} failed: {type(exc).__name__}") from exc


def fetch_issue(repository: str, number: str, token: str) -> dict:
    return _request("GET", f"/repos/{repository}/issues/{number}", token)


def fetch_comments(repository: str, number: str, token: str) -> list[dict]:
    document = _request("GET", f"/repos/{repository}/issues/{number}/comments?per_page=100", token)
    if not isinstance(document, list):
        raise WorkerError("The Issue comments are malformed.")
    return document


def post_comment(repository: str, number: str, body: str, token: str) -> dict:
    return _request("POST", f"/repos/{repository}/issues/{number}/comments", token, {"body": body})


def _plan_comments(comments: list[dict], digest: str) -> list[dict]:
    return [
        comment for comment in comments
        if isinstance(comment.get("body"), str)
        and PLAN_MARKER in comment["body"]
        and digest in comment["body"]
    ]


def publish_plan(
    task: dict,
    comments: list[dict],
    *,
    repository: str,
    token: str,
    post: Callable[[str, str, str, str], dict] = post_comment,
) -> dict:
    """Post the plan once, then report the approval state of exactly that plan."""
    plan = plan_for_task(task)
    body = plan_comment(plan)
    posted = _plan_comments(comments, plan["digest"])
    already_posted = bool(posted)
    if not already_posted:
        posted = [post(repository, str(task["task_id"]), body, token)]
    return {
        "plan": plan,
        "body": body,
        "posted": not already_posted,
        "comment": posted[0],
    }


def approval_state(
    plan: dict,
    comments: list[dict],
    *,
    owner: str,
    posted_at: Any,
) -> dict:
    """Approved only by the owner, only after the plan, only for this digest."""
    try:
        approval = require_approval(
            plan, comments=comments, owner=owner, plan_created_at=posted_at
        )
    except WorkerError as exc:
        return {"approved": False, "reason": str(exc), "approved_by": None}
    return {"approved": True, "reason": "", "approved_by": approval.author}


def _comment_time(comment: dict) -> datetime:
    value = comment.get("created_at")
    if not isinstance(value, str) or not value:
        raise WorkerError("The plan comment has no timestamp.")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise WorkerError("The plan comment timestamp is malformed.") from exc
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    number = os.environ.get("MOMO_TASK_ISSUE_NUMBER", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    output_path = os.environ.get("GITHUB_OUTPUT", "")
    owner = repository.split("/")[0]
    task = parse_task_issue(fetch_issue(repository, number, token))
    result = publish_plan(
        task, fetch_comments(repository, number, token),
        repository=repository, token=token,
    )
    state = approval_state(
        result["plan"], fetch_comments(repository, number, token),
        owner=owner, posted_at=_comment_time(result["comment"]),
    )
    summary = {
        "task_id": task["task_id"],
        "digest": result["plan"]["digest"],
        "posted": result["posted"],
        "approved": state["approved"],
        "approved_by": state["approved_by"],
        "reason": state["reason"],
    }
    print(json.dumps(summary, ensure_ascii=False))
    if output_path:
        with open(output_path, "a", encoding="utf-8") as handle:
            handle.write(f"approved={'true' if state['approved'] else 'false'}\n")
            handle.write(f"digest={result['plan']['digest']}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
