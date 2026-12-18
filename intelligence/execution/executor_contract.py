# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Request/response contract between the runtime and a future tool executor.

The executor is not implemented yet. This module defines exactly what a request
may contain, what the host must decide before anything is launched, and the
decision object that is returned. ``plan_execution`` never executes: it either
refuses with a stable code or returns an ``ExecutionPlan`` describing precisely
what a sandboxed worker would be asked to do.

Refusal is the default. ``ExecutorPolicy.enabled`` starts False and the runtime
keeps reporting ``tool_execution: disabled`` until the isolation profile in
docs/LINUX_EXECUTION_SANDBOX.md is implemented and its adversarial matrix passes.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime

from intelligence.execution.operations import OperationError, OperationRegistry
from intelligence.runtime.momo_runtime import Risk

ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
APPROVAL_REQUIRED = frozenset({Risk.R3, Risk.R4})

# Stable refusal codes. Callers and audit records depend on these strings.
DENIED_EXECUTOR_DISABLED = "executor_disabled"
DENIED_INVALID_REQUEST = "invalid_request"
DENIED_UNKNOWN_OPERATION = "unknown_operation"
DENIED_INVALID_ARGUMENTS = "invalid_arguments"
DENIED_APPROVAL_REQUIRED = "approval_required"
DENIED_APPROVAL_MISMATCH = "approval_mismatch"
DENIED_PROFILE_UNAVAILABLE = "sandbox_profile_unavailable"
PLANNED = "planned"


class ContractError(ValueError):
    """Raised when a request cannot even be parsed into the contract."""


def _identifier(name: str, value: object) -> str:
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ContractError(f"{name} must match {ID_PATTERN.pattern}")
    return value


@dataclass(frozen=True)
class ExecutionRequest:
    """One request to run one operation for one task step."""

    request_id: str
    task_id: str
    step_id: str
    operation_id: str
    arguments: dict[str, object] = field(default_factory=dict)
    approval_digest: str | None = None
    requested_at: str = ""

    def __post_init__(self) -> None:
        _identifier("request_id", self.request_id)
        _identifier("task_id", self.task_id)
        _identifier("step_id", self.step_id)
        _identifier("operation_id", self.operation_id)
        if not isinstance(self.arguments, dict):
            raise ContractError("arguments must be an object")
        if self.approval_digest is not None and not re.fullmatch(r"[0-9a-f]{64}", self.approval_digest):
            raise ContractError("approval_digest must be a lowercase sha256 hex digest")
        if self.requested_at:
            try:
                moment = datetime.fromisoformat(self.requested_at)
            except ValueError as exc:
                raise ContractError("requested_at must be an ISO-8601 timestamp") from exc
            if moment.tzinfo is None:
                raise ContractError("requested_at must be timezone-aware")


@dataclass(frozen=True)
class ExecutionPlan:
    """Everything a sandboxed worker would need, with no side effect applied."""

    request_id: str
    operation_id: str
    version: int
    risk: Risk
    sandbox_profile: str
    arguments: dict[str, object]
    digest: str
    idempotency_key: str
    timeout_seconds: int
    max_memory_mb: int
    max_processes: int
    network: str


@dataclass(frozen=True)
class ExecutionDecision:
    status: str
    code: str
    detail: str = ""
    plan: ExecutionPlan | None = None

    @property
    def allowed(self) -> bool:
        return self.status == PLANNED


@dataclass(frozen=True)
class ExecutorPolicy:
    """Host-side switches. Everything is closed unless the operator opens it."""

    enabled: bool = False
    allowed_profiles: frozenset[str] = frozenset()
    require_approval_for: frozenset[Risk] = APPROVAL_REQUIRED


def idempotency_key(request: ExecutionRequest, digest: str) -> str:
    payload = f"{request.task_id}:{request.step_id}:{request.operation_id}:{digest}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _refuse(code: str, detail: str = "") -> ExecutionDecision:
    return ExecutionDecision(status="denied", code=code, detail=detail)


def enabled_policy(
    profiles: frozenset[str],
    *,
    adversarial_passed: bool,
) -> ExecutorPolicy:
    """Open execution only for a host that proved the isolation matrix.

    The caller passes the result of the adversarial self-test. Anything other
    than a pass leaves the policy closed, so a host that never ran the matrix
    cannot execute by accident.
    """
    if not adversarial_passed:
        return ExecutorPolicy()
    return ExecutorPolicy(enabled=True, allowed_profiles=frozenset(profiles))


def plan_execution(
    registry: OperationRegistry,
    request: ExecutionRequest,
    policy: ExecutorPolicy | None = None,
) -> ExecutionDecision:
    """Decide what would happen. Never launches anything."""
    policy = policy or ExecutorPolicy()
    if not policy.enabled:
        return _refuse(DENIED_EXECUTOR_DISABLED, "tool execution is disabled on this host")

    try:
        call = registry.validate(request.operation_id, request.arguments)
    except OperationError as exc:
        code = DENIED_UNKNOWN_OPERATION if str(exc).startswith("unknown operation") else DENIED_INVALID_ARGUMENTS
        return _refuse(code, str(exc))

    if call.risk in policy.require_approval_for:
        if request.approval_digest is None:
            return _refuse(DENIED_APPROVAL_REQUIRED, f"{call.risk.value} requires an approval digest")
        if request.approval_digest != call.digest:
            return _refuse(DENIED_APPROVAL_MISMATCH, "approval digest does not bind these arguments")

    if call.sandbox_profile not in policy.allowed_profiles:
        return _refuse(
            DENIED_PROFILE_UNAVAILABLE,
            f"sandbox profile {call.sandbox_profile!r} is not available on this host",
        )

    spec = registry.get(call.operation_id)
    return ExecutionDecision(
        status=PLANNED,
        code=PLANNED,
        plan=ExecutionPlan(
            request_id=request.request_id,
            operation_id=call.operation_id,
            version=call.version,
            risk=call.risk,
            sandbox_profile=call.sandbox_profile,
            arguments=call.arguments,
            digest=call.digest,
            idempotency_key=idempotency_key(request, call.digest),
            timeout_seconds=spec.timeout_seconds,
            max_memory_mb=spec.max_memory_mb,
            max_processes=spec.max_processes,
            network=spec.network,
        ),
    )


def decision_json(decision: ExecutionDecision) -> str:
    """Stable JSON for audit records; plans are included only when one exists."""
    payload: dict[str, object] = {"status": decision.status, "code": decision.code}
    if decision.detail:
        payload["detail"] = decision.detail
    if decision.plan is not None:
        payload["plan"] = {
            "request_id": decision.plan.request_id,
            "operation_id": decision.plan.operation_id,
            "version": decision.plan.version,
            "risk": decision.plan.risk.value,
            "sandbox_profile": decision.plan.sandbox_profile,
            "digest": decision.plan.digest,
            "idempotency_key": decision.plan.idempotency_key,
            "timeout_seconds": decision.plan.timeout_seconds,
            "max_memory_mb": decision.plan.max_memory_mb,
            "max_processes": decision.plan.max_processes,
            "network": decision.plan.network,
            "arguments": decision.plan.arguments,
        }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
