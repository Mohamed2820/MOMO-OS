# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Typed operation catalog for the MOMO executor.

An operation is the only thing a worker may be asked to perform. Each one
declares its risk class, the capabilities it needs, its strict input schema and
the resource budget it runs under. Nothing here executes anything: the catalog
validates and canonicalises a call so the trusted executor can dispatch it
under an OS sandbox that is chosen by the operation, never by the caller.

See docs/LINUX_EXECUTION_SANDBOX.md for the isolation profile each operation
must run under.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from intelligence.runtime.momo_runtime import Risk

ALLOWED_FIELD_TYPES = frozenset({"string", "integer", "boolean", "path"})
ALLOWED_NETWORK = frozenset({"none", "loopback"})
MAX_FIELD_BYTES = 4096
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class OperationError(ValueError):
    """Raised when an operation is unknown or a call does not satisfy its schema."""


@dataclass(frozen=True)
class FieldSpec:
    name: str
    kind: str
    required: bool = True
    max_bytes: int = 256
    pattern: str | None = None
    description: str = ""


@dataclass(frozen=True)
class OperationSpec:
    operation_id: str
    version: int
    risk: Risk
    capabilities: tuple[str, ...]
    fields: tuple[FieldSpec, ...]
    timeout_seconds: int
    max_memory_mb: int
    max_processes: int
    network: str = "none"
    idempotency: str = "required"
    sandbox_profile: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)+", self.operation_id):
            raise OperationError(f"invalid operation id: {self.operation_id!r}")
        if self.version < 1:
            raise OperationError("operation version must be positive")
        if self.network not in ALLOWED_NETWORK:
            raise OperationError(f"invalid network policy: {self.network!r}")
        if self.timeout_seconds < 1 or self.max_memory_mb < 1 or self.max_processes < 1:
            raise OperationError("resource budget values must be positive")
        names = [spec.name for spec in self.fields]
        if len(names) != len(set(names)):
            raise OperationError(f"duplicate field in {self.operation_id}")
        for spec in self.fields:
            if spec.kind not in ALLOWED_FIELD_TYPES:
                raise OperationError(f"invalid field type: {spec.kind!r}")

    def field(self, name: str) -> FieldSpec:
        for spec in self.fields:
            if spec.name == name:
                return spec
        raise OperationError(f"{self.operation_id} has no field {name!r}")


@dataclass(frozen=True)
class OperationCall:
    """A validated, canonicalised call that the executor may dispatch."""

    operation_id: str
    version: int
    risk: Risk
    sandbox_profile: str
    arguments: dict[str, object] = field(default_factory=dict)
    digest: str = ""


def _check_path(name: str, value: str) -> str:
    if not value:
        raise OperationError(f"{name} must not be empty")
    if value != value.strip():
        raise OperationError(f"{name} must not have leading or trailing whitespace")
    if _CONTROL_CHARS.search(value):
        raise OperationError(f"{name} contains control characters")
    if "\\" in value:
        raise OperationError(f"{name} must use forward slashes")
    if value.startswith("/") or value.startswith("~"):
        raise OperationError(f"{name} must be relative to the task workspace")
    if "//" in value:
        raise OperationError(f"{name} must not contain an empty segment")
    if any(part in {"", ".", ".."} for part in value.split("/")):
        raise OperationError(f"{name} must not contain '.' or '..' segments")
    return value


def validate_arguments(spec: OperationSpec, arguments: dict[str, object]) -> dict[str, object]:
    """Return canonical arguments or raise OperationError. Unknown fields are rejected."""
    if not isinstance(arguments, dict):
        raise OperationError("arguments must be an object")
    known = {item.name for item in spec.fields}
    unknown = set(arguments) - known
    if unknown:
        raise OperationError(f"unknown arguments: {', '.join(sorted(unknown))}")
    canonical: dict[str, object] = {}
    for item in spec.fields:
        if item.name not in arguments:
            if item.required:
                raise OperationError(f"missing required argument: {item.name}")
            continue
        value = arguments[item.name]
        if item.kind == "boolean":
            if not isinstance(value, bool):
                raise OperationError(f"{item.name} must be a boolean")
            canonical[item.name] = value
            continue
        if item.kind == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise OperationError(f"{item.name} must be an integer")
            canonical[item.name] = value
            continue
        if not isinstance(value, str):
            raise OperationError(f"{item.name} must be a string")
        encoded = value.encode("utf-8")
        if len(encoded) > min(item.max_bytes, MAX_FIELD_BYTES):
            raise OperationError(f"{item.name} exceeds {item.max_bytes} bytes")
        if item.pattern and not re.fullmatch(item.pattern, value):
            raise OperationError(f"{item.name} does not match the expected pattern")
        canonical[item.name] = _check_path(item.name, value) if item.kind == "path" else value
    return canonical


def call_digest(operation_id: str, version: int, arguments: dict[str, object]) -> str:
    payload = json.dumps(
        {"operation": operation_id, "version": version, "arguments": arguments},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class OperationRegistry:
    """Lookup table for the operations this build is allowed to dispatch."""

    def __init__(self, operations: tuple[OperationSpec, ...] = ()) -> None:
        self._operations: dict[str, OperationSpec] = {}
        for spec in operations:
            self.register(spec)

    def register(self, spec: OperationSpec) -> None:
        if spec.operation_id in self._operations:
            raise OperationError(f"duplicate operation id: {spec.operation_id}")
        self._operations[spec.operation_id] = spec

    def get(self, operation_id: str) -> OperationSpec:
        try:
            return self._operations[operation_id]
        except KeyError:
            raise OperationError(f"unknown operation: {operation_id}") from None

    def operations(self) -> tuple[OperationSpec, ...]:
        return tuple(self._operations[key] for key in sorted(self._operations))

    def validate(self, operation_id: str, arguments: dict[str, object]) -> OperationCall:
        spec = self.get(operation_id)
        canonical = validate_arguments(spec, arguments)
        return OperationCall(
            operation_id=spec.operation_id,
            version=spec.version,
            risk=spec.risk,
            sandbox_profile=spec.sandbox_profile,
            arguments=canonical,
            digest=call_digest(spec.operation_id, spec.version, canonical),
        )


DEFAULT_OPERATIONS: tuple[OperationSpec, ...] = (
    OperationSpec(
        operation_id="fs.list",
        version=1,
        risk=Risk.R1,
        capabilities=("fs.read",),
        fields=(
            FieldSpec("path", "path", max_bytes=256, description="Directory relative to the task workspace"),
            FieldSpec("limit", "integer", required=False, description="Maximum entries to return"),
        ),
        timeout_seconds=10,
        max_memory_mb=256,
        max_processes=4,
        sandbox_profile="momo-fs-read",
        description="List a directory inside the task workspace.",
    ),
    OperationSpec(
        operation_id="fs.read",
        version=1,
        risk=Risk.R1,
        capabilities=("fs.read",),
        fields=(
            FieldSpec("path", "path", max_bytes=256, description="File relative to the task workspace"),
            FieldSpec("max_bytes", "integer", required=False, description="Upper bound on bytes returned"),
        ),
        timeout_seconds=10,
        max_memory_mb=256,
        max_processes=4,
        sandbox_profile="momo-fs-read",
        description="Read a bounded slice of a file inside the task workspace.",
    ),
    OperationSpec(
        operation_id="sys.info",
        version=1,
        risk=Risk.R0,
        capabilities=(),
        fields=(),
        timeout_seconds=5,
        max_memory_mb=256,
        max_processes=2,
        sandbox_profile="momo-sys-info",
        description="Report kernel, architecture and MOMO release identity.",
    ),
)


def default_registry() -> OperationRegistry:
    return OperationRegistry(DEFAULT_OPERATIONS)
