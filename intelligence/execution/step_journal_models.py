# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Data model for the durable step-execution journal.

Split out of ``step_journal`` so the record types can be imported without
pulling in the SQLite journal implementation.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from intelligence.runtime.momo_runtime import Risk


class StepExecutionStatus(str, Enum):
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    NEEDS_REVIEW = "needs_review"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class StepExecution:
    task_id: str
    step_id: str
    risk: Risk
    status: StepExecutionStatus
    attempt: int
    retry_limit: int
    idempotency_key: str
    cancel_requested: bool
    last_error: str | None
    result_sha256: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class StepExecutionEvent:
    event_id: int
    task_id: str
    step_id: str
    at: str
    previous: str | None
    current: str
    reason: str


class StepExecutionNotFoundError(KeyError):
    """Raised when a task step has no execution record."""


