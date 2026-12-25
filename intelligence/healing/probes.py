# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Health probes: the only evidence the loop trusts before and after a repair.

A service is healthy when its own HTTP endpoint answers 200 on loopback. A
process being alive is not health: the loop treats it as supporting evidence
only, because a crashed worker can leave a parent process that answers nothing.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from datetime import datetime, timezone

from .models import HealthStatus, ServiceSpec
from .supervisor import ProcessSupervisor


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class HttpHealthProbe:
    def __init__(self, timeout: float = 2.0) -> None:
        self.timeout = timeout

    def check(self, spec: ServiceSpec) -> HealthStatus:
        if not spec.health_url:
            return HealthStatus(False, "no health_url configured", _now())
        request = urllib.request.Request(spec.health_url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310 - loopback only
                code = response.getcode()
                body = response.read(200).decode("utf-8", "replace").strip()
        except urllib.error.HTTPError as error:
            return HealthStatus(False, f"HTTP {error.code}", _now(), (f"GET {spec.health_url} -> {error.code}",))
        except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as error:
            reason = getattr(error, "reason", error)
            return HealthStatus(False, f"unreachable: {reason}", _now(), (f"GET {spec.health_url} -> {reason}",))
        healthy = code == 200
        return HealthStatus(
            healthy,
            f"HTTP {code}",
            _now(),
            (f"GET {spec.health_url} -> {code} {body[:120]}".strip(),),
        )


class ServiceProbe:
    """HTTP health plus process evidence, so a diagnosis has both sides."""

    def __init__(self, supervisor: ProcessSupervisor | None = None, timeout: float = 2.0) -> None:
        self.supervisor = supervisor or ProcessSupervisor()
        self.http = HttpHealthProbe(timeout=timeout)

    def check(self, spec: ServiceSpec) -> HealthStatus:
        http = self.http.check(spec)
        process = self.supervisor.status(spec)
        evidence = http.evidence + (f"process: {process.detail}",)
        return HealthStatus(http.healthy, http.detail, http.checked_at, evidence)
