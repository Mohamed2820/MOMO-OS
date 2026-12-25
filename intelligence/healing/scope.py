# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The scope boundary: what the loop may touch, and the shape of a refusal.

The guard is the single place that decides whether a proposed repair is inside
the boundary. It answers three questions, in order: is the service registered,
is this operation allowed for that service, and do the arguments stay inside the
service's own state directory. A refusal always names the rule it broke, so the
journal can record a refused attempt with a reason instead of a silent no-op.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from intelligence.execution.operations import OperationCall, OperationError

from . import operations as catalog
from .models import HealingError, ServiceSpec

_SHELL_METACHARACTERS = re.compile(r"[;|&$`<>(){}\[\]*?!#\n\r\x00]")
_LOOKS_LIKE_PATH = re.compile(r"^(/|~|\.\.)")
MAX_REPAIR_STEPS = 3


class ScopeRefusal(HealingError):
    """Raised when a proposed repair is outside the loop's authority."""


@dataclass(frozen=True)
class HealingPolicy:
    """An explicit, recorded pre-authorization for one set of services."""

    services: dict[str, ServiceSpec]
    allowed_operations: dict[str, frozenset[str]]
    operator: str
    max_steps: int = MAX_REPAIR_STEPS

    def __post_init__(self) -> None:
        if not self.operator.strip():
            raise HealingError("a healing policy needs the operator who granted it")
        for service_id, spec in self.services.items():
            if spec.service_id != service_id:
                raise HealingError(f"service key {service_id!r} does not match its spec")
        for service_id, allowed in self.allowed_operations.items():
            if service_id not in self.services:
                raise HealingError(f"policy names an unregistered service: {service_id}")
            for operation_id in allowed:
                if operation_id not in {spec.operation_id for spec in catalog.HEALING_OPERATIONS}:
                    raise HealingError(f"policy names an unknown operation: {operation_id}")

    def service(self, service_id: str) -> ServiceSpec:
        try:
            return self.services[service_id]
        except KeyError:
            raise ScopeRefusal(f"service {service_id!r} is not registered in the healing policy") from None

    def allows(self, service_id: str, operation_id: str) -> bool:
        return operation_id in self.allowed_operations.get(service_id, frozenset())


class ScopeGuard:
    def __init__(self, policy: HealingPolicy) -> None:
        self.policy = policy

    def check(self, operation_id: str, arguments: dict[str, object]) -> OperationCall:
        """Return the canonical call, or raise ScopeRefusal naming the broken rule."""
        service_id = arguments.get("service")
        if not isinstance(service_id, str):
            raise ScopeRefusal("a repair must name its service")
        spec = self.policy.service(service_id)
        try:
            call = catalog.validate(operation_id, arguments)
        except OperationError as error:
            raise ScopeRefusal(f"operation rejected by its schema: {error}") from error
        if not self.policy.allows(service_id, operation_id):
            raise ScopeRefusal(f"operation {operation_id} is not allowed on service {service_id}")
        self._check_arguments(spec, call)
        return call

    @staticmethod
    def _check_arguments(spec: ServiceSpec, call: OperationCall) -> None:
        for name, value in call.arguments.items():
            if not isinstance(value, str):
                continue
            if name == "reason":
                # Free text for the journal: it is never dispatched anywhere, so it
                # may carry punctuation, but not control characters.
                if any(ord(char) < 32 for char in value):
                    raise ScopeRefusal("argument reason contains a control character")
                continue
            if _SHELL_METACHARACTERS.search(value):
                raise ScopeRefusal(f"argument {name} contains a shell metacharacter")
            if _LOOKS_LIKE_PATH.match(value):
                raise ScopeRefusal(f"argument {name} points outside the service state directory")
            if name == "service" and value != spec.service_id:
                raise ScopeRefusal("argument service does not match the registered service")
        for name, value in call.arguments.items():
            if isinstance(value, str) and spec.state_dir in value:
                if not spec.contains(value):
                    raise ScopeRefusal(f"argument {name} is outside the service state directory")

    def check_plan(self, calls: tuple[OperationCall, ...]) -> None:
        if not calls:
            raise ScopeRefusal("a repair plan needs at least one step")
        if len(calls) > self.policy.max_steps:
            raise ScopeRefusal(
                f"a repair plan may hold at most {self.policy.max_steps} steps, got {len(calls)}"
            )
