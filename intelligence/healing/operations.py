# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The complete set of operations the healing loop may dispatch.

There is no shell here and no free-form command. A repair is one of these typed
operations, with a strict schema, a risk class and a fixed sandbox profile. The
catalog is deliberately tiny: anything not listed cannot be proposed, approved
or executed, and an unknown operation is a refusal rather than an error to work
around.
"""
from __future__ import annotations

from intelligence.execution.operations import (
    FieldSpec,
    OperationCall,
    OperationRegistry,
    OperationSpec,
)
from intelligence.runtime.momo_runtime import Risk

SERVICE_FIELD = FieldSpec(
    "service",
    "string",
    max_bytes=32,
    pattern=r"[a-z][a-z0-9-]{2,31}",
    description="Registered service id",
)
REASON_FIELD = FieldSpec(
    "reason",
    "string",
    required=False,
    max_bytes=200,
    description="Why the loop proposes this operation",
)

HEALING_OPERATIONS: tuple[OperationSpec, ...] = (
    OperationSpec(
        operation_id="svc.status",
        version=1,
        risk=Risk.R0,
        capabilities=(),
        fields=(SERVICE_FIELD,),
        timeout_seconds=5,
        max_memory_mb=128,
        max_processes=2,
        sandbox_profile="momo-svc-observe",
        description="Report whether the registered service answers its own health check.",
    ),
    OperationSpec(
        operation_id="svc.restart",
        version=1,
        risk=Risk.R3,
        capabilities=("svc.control",),
        fields=(SERVICE_FIELD, REASON_FIELD),
        timeout_seconds=30,
        max_memory_mb=256,
        max_processes=8,
        sandbox_profile="momo-svc-control",
        description="Stop and start the service's registered command.",
    ),
    OperationSpec(
        operation_id="svc.start",
        version=1,
        risk=Risk.R3,
        capabilities=("svc.control",),
        fields=(SERVICE_FIELD, REASON_FIELD),
        timeout_seconds=30,
        max_memory_mb=256,
        max_processes=8,
        sandbox_profile="momo-svc-control",
        description="Start the service's registered command.",
    ),
    OperationSpec(
        operation_id="svc.stop",
        version=1,
        risk=Risk.R3,
        capabilities=("svc.control",),
        fields=(SERVICE_FIELD, REASON_FIELD),
        timeout_seconds=30,
        max_memory_mb=256,
        max_processes=8,
        sandbox_profile="momo-svc-control",
        description="Stop the service if, and only if, the pid really is its own.",
    ),
    OperationSpec(
        operation_id="svc.state.restore",
        version=1,
        risk=Risk.R3,
        capabilities=("svc.state",),
        fields=(SERVICE_FIELD, REASON_FIELD),
        timeout_seconds=15,
        max_memory_mb=128,
        max_processes=4,
        sandbox_profile="momo-svc-state",
        description="Restore the service's own state file from its backup copy.",
    ),
)


def healing_registry() -> OperationRegistry:
    return OperationRegistry(HEALING_OPERATIONS)


def validate(operation_id: str, arguments: dict[str, object]) -> OperationCall:
    return healing_registry().validate(operation_id, arguments)


def operation(operation_id: str) -> OperationSpec:
    return healing_registry().get(operation_id)
