# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Running the container's two commands, behind a seam a test can watch.

Nothing in this module runs on import, and nothing runs unless every gate passes:

1. the layer is on (it ships off);
2. the kernel has what the probe asked for;
3. the image is on disk and is the image the plan names, when a plan is given.

The command itself is handed to an executor. The real one is ``ProcessExecutor``,
which runs argv without a shell and with a timeout; the tests hand in a fake and
assert the exact argv, so a test never starts a container and never needs root.

A run reports what happened: the return code, whether it timed out, and the tail of
what the command said. It does not retry, does not guess, and does not translate a
failure into success.
"""
from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from intelligence.compat.config import ContainerError, ContainerSpec, start_plan
from intelligence.compat.image import ImagePlan, verify
from intelligence.compat.probe import Capabilities

MAX_OUTPUT = 4000
DEFAULT_TIMEOUT = 120.0


class RunnerError(RuntimeError):
    """Raised when the container cannot be run as asked."""


@dataclass(frozen=True)
class Result:
    """What a command did."""

    argv: tuple[str, ...]
    code: int
    timed_out: bool = False
    output: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out

    def as_json(self) -> dict[str, object]:
        return {"argv": list(self.argv), "code": self.code, "timed_out": self.timed_out,
                "ok": self.ok, "output": self.output}


class Executor(Protocol):
    """The seam: anything that can run argv and come back."""

    def run(self, argv: Sequence[str], timeout: float) -> Result: ...


class ProcessExecutor:
    """The real executor: argv, no shell, a timeout, and a bounded tail of output."""

    def run(self, argv: Sequence[str], timeout: float) -> Result:
        try:
            finished = subprocess.run(list(argv), capture_output=True, timeout=timeout,
                                      shell=False, check=False)
        except subprocess.TimeoutExpired:
            return Result(argv=tuple(argv), code=-1, timed_out=True)
        except OSError as error:
            raise RunnerError(f"مش قادر أشغّل الأمر: {error}") from error
        text = (finished.stdout or b"") + (finished.stderr or b"")
        return Result(argv=tuple(argv), code=int(finished.returncode),
                      output=text.decode("utf-8", "replace")[-MAX_OUTPUT:])


class ContainerRunner:
    """The gates, then the two commands, then the truth about what happened."""

    def __init__(self, executor: Executor | None = None,
                 timeout: float = DEFAULT_TIMEOUT) -> None:
        self.executor = executor or ProcessExecutor()
        self.timeout = timeout

    def gate(self, spec: ContainerSpec, capabilities: Capabilities,
             image: Path | None = None, plan: ImagePlan | None = None) -> list[str]:
        """The exact commands that would run, or the reason they will not."""
        try:
            plan_commands = start_plan(spec, capabilities)
        except ContainerError as error:
            # One error type at this seam: whatever refused, the caller hears it here.
            raise RunnerError(str(error)) from error
        if image is None:
            raise RunnerError("مفيش صورة على الجهاز، مفيش حاجة تتشغّل")
        path = Path(image)
        if not path.is_file():
            raise RunnerError("ملف الصورة مش موجود")
        if plan is not None and not verify(path, plan):
            raise RunnerError("الصورة مش مطابقة للبصمة، مش هشغّلها")
        return plan_commands

    def start(self, spec: ContainerSpec, capabilities: Capabilities,
              image: Path | None = None, plan: ImagePlan | None = None) -> list[Result]:
        """Run create then start, and stop at the first failure."""
        commands = self.gate(spec, capabilities, image=image, plan=plan)
        results: list[Result] = []
        for command in commands:
            result = self.executor.run(command.split(), self.timeout)
            results.append(result)
            if not result.ok:
                break
        return results

    def stop(self, spec: ContainerSpec) -> Result:
        """Ask the container to stop. A refusal here is reported, not swallowed."""
        try:
            return self.executor.run(["lxc-stop", "-n", spec.name], self.timeout)
        except ContainerError as error:  # pragma: no cover - defensive
            raise RunnerError(str(error)) from error


__all__ = ["ContainerRunner", "DEFAULT_TIMEOUT", "Executor", "MAX_OUTPUT", "ProcessExecutor",
           "Result", "RunnerError"]
