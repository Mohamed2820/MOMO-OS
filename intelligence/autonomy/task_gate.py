"""Gate one whole MOMO CELL task: plan, human approval, limits, journal.

The sandbox answers "what may this process touch". This module answers the same
question one level up: what may this whole task touch. A task runs only when a
plan derived from its Issue exists, a human owner approved that exact plan, the
plan stays inside the scope the contract named, and every step is journalled.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from collections.abc import Iterable
from typing import Any

from intelligence.autonomy.policy import WorkerError, _allowed

PLAN_MARKER = "MOMO CELL PLAN"
APPROVAL_LABEL = "momo-cell:approved"
APPROVAL_WORDS = ("approved", "approve", "موافق")
MAX_SCOPE_FILES = 8
MAX_PATCH_BYTES = 48_000


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def plan_for_task(task: dict[str, Any]) -> dict[str, Any]:
    """Build the only plan this task may run, from the contract and nothing else."""
    if not isinstance(task, dict):
        raise WorkerError("A plan needs a parsed task contract")
    for field in ("task_id", "brief_sha256", "acceptance_criteria"):
        if not task.get(field):
            raise WorkerError("The task contract is missing " + field)
    files = task.get("files_in_scope")
    if not isinstance(files, list) or not files:
        raise WorkerError("A plan needs at least one file in scope")
    if len(files) > MAX_SCOPE_FILES:
        raise WorkerError("A plan may not exceed eight files in scope")
    for path in files:
        if not isinstance(path, str) or not _allowed(path):
            raise WorkerError("The plan may not include a prohibited path: " + str(path))
    steps = [
        "read the files in scope",
        "produce one patch limited to the files in scope",
        "run the repository validation suite",
        "publish a candidate branch for human review",
    ]
    plan: dict[str, Any] = {
        "task_id": task["task_id"],
        "brief_sha256": task["brief_sha256"],
        "files_in_scope": sorted(files),
        "acceptance_criteria": list(task["acceptance_criteria"]),
        "steps": steps,
        "limits": {
            "max_files": len(files),
            "max_patch_bytes": MAX_PATCH_BYTES,
            "network": "none",
            "merge": "human only",
        },
    }
    plan["digest"] = plan_digest(plan)
    return plan


def plan_digest(plan: dict[str, Any]) -> str:
    """Digest of the plan's content, never of the digest itself."""
    body = {key: value for key, value in plan.items() if key != "digest"}
    return _sha256(_canonical(body))


def plan_comment(plan: dict[str, Any]) -> str:
    """The comment a human reads before approving, carrying the digest."""
    lines = [
        f"## {PLAN_MARKER} — task #{plan['task_id']}",
        "",
        f"**Digest:** `{plan['digest']}`",
        "",
        "### Files in scope",
    ]
    lines += [f"- `{path}`" for path in plan["files_in_scope"]]
    lines += ["", "### Steps"]
    lines += [f"{index}. {step}" for index, step in enumerate(plan["steps"], start=1)]
    lines += ["", "### Limits"]
    lines += [f"- {key}: {value}" for key, value in plan["limits"].items()]
    lines += [
        "",
        (
            f"Approve by commenting `{APPROVAL_WORDS[0]} {plan['digest']}` "
            f"or by adding the `{APPROVAL_LABEL}` label after reading this plan."
        ),
    ]
    return "\n".join(lines)


def _as_time(value: Any) -> datetime:
    if not isinstance(value, str) or not value:
        raise WorkerError("An approval needs a timestamp")
    text = value.replace("Z", "+00:00")
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise WorkerError("An approval timestamp is malformed") from exc
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment


@dataclass(frozen=True)
class Approval:
    """One human go-ahead, bound to exactly one plan digest."""

    digest: str
    author: str
    approved_at: datetime
    source: str


def _owner_matches(author: Any, owner: str) -> bool:
    return isinstance(author, str) and author.strip().lower() == owner.strip().lower()


def approval_from_comments(
    comments: Iterable[dict[str, Any]],
    *,
    plan: dict[str, Any],
    owner: str,
    plan_created_at: datetime,
) -> Approval | None:
    """The newest comment from the repository owner that approves this digest."""
    found: list[Approval] = []
    for comment in comments:
        if not isinstance(comment, dict):
            continue
        user = comment.get("user") or {}
        if not _owner_matches(user.get("login"), owner):
            continue
        body = comment.get("body")
        if not isinstance(body, str) or plan["digest"] not in body:
            continue
        lowered = body.lower()
        if not any(word in lowered for word in APPROVAL_WORDS):
            continue
        approved_at = _as_time(comment.get("created_at"))
        if approved_at <= plan_created_at:
            continue
        found.append(Approval(plan["digest"], user["login"], approved_at, "comment"))
    if not found:
        return None
    return max(found, key=lambda item: item.approved_at)


def approval_from_labels(
    labels: Iterable[dict[str, Any]],
    *,
    plan: dict[str, Any],
    owner: str,
    plan_created_at: datetime,
) -> Approval | None:
    """A label only counts when the owner applied it after the plan existed."""
    for label in labels:
        if not isinstance(label, dict) or label.get("name") != APPROVAL_LABEL:
            continue
        applied_by = (label.get("applied_by") or {}).get("login")
        if not _owner_matches(applied_by, owner):
            return None
        applied_at = label.get("applied_at")
        if not applied_at:
            return None
        moment = _as_time(applied_at)
        if moment <= plan_created_at:
            return None
        return Approval(plan["digest"], applied_by, moment, "label")
    return None


def require_approval(
    plan: dict[str, Any],
    *,
    comments: Iterable[dict[str, Any]],
    labels: Iterable[dict[str, Any]],
    owner: str,
    plan_created_at: datetime,
) -> Approval:
    """Fail closed: no approval path, no run."""
    approval = approval_from_comments(
        comments, plan=plan, owner=owner, plan_created_at=plan_created_at
    ) or approval_from_labels(
        labels, plan=plan, owner=owner, plan_created_at=plan_created_at
    )
    if approval is None:
        raise WorkerError(
            "No human approval from the repository owner covers plan " + plan["digest"]
        )
    if approval.digest != plan["digest"]:
        raise WorkerError("The approval does not match the current plan digest")
    return approval


class TaskJournal:
    """An append-only record whose entries chain, so a gap shows."""

    def __init__(self, path: Path | str) -> None:
        if not path:
            raise WorkerError("A task run needs a journal path")
        self.path = Path(path)
        self._last = self._tail_digest()

    def _tail_digest(self) -> str:
        if not self.path.exists():
            return "0" * 64
        last = "0" * 64
        with self.path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    last = json.loads(line)["entry_digest"]
                except (ValueError, KeyError) as exc:
                    raise WorkerError("The task journal is corrupt") from exc
        return last

    def record(self, step: str, **fields: Any) -> dict[str, Any]:
        if not isinstance(step, str) or not step.strip():
            raise WorkerError("A journal entry needs a step name")
        entry = {
            "step": step,
            "at": datetime.now(UTC).isoformat(),
            "prev": self._last,
            **fields,
        }
        entry["entry_digest"] = _sha256(self._last + _canonical(entry))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(_canonical(entry) + "\n")
        self._last = entry["entry_digest"]
        return entry


def open_task(
    task: dict[str, Any],
    *,
    comments: Iterable[dict[str, Any]],
    labels: Iterable[dict[str, Any]],
    owner: str,
    plan_created_at: datetime,
    journal_path: Path | str,
) -> tuple[dict[str, Any], Approval, TaskJournal]:
    """Everything a task needs before its first step, or a refusal."""
    plan = plan_for_task(task)
    approval = require_approval(
        plan,
        comments=comments,
        labels=labels,
        owner=owner,
        plan_created_at=plan_created_at,
    )
    journal = TaskJournal(journal_path)
    journal.record(
        "task opened",
        task_id=plan["task_id"],
        digest=plan["digest"],
        approved_by=approval.author,
        approved_at=approval.approved_at.isoformat(),
        approval_source=approval.source,
    )
    return plan, approval, journal
