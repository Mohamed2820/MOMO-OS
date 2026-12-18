# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Every command the terminal saw, in a local log on this device.

The log is one JSON object per line: what was asked, what the policy said, and
what came back. It never leaves the device, it is bounded, and when it grows
past its size the previous file is kept as ``.1`` so the newest entries survive.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

MAX_BYTES = 1024 * 1024
DEFAULT_LIMIT = 200
LOG_ENV = "MOMO_TERMINAL_LOG"


def default_path() -> Path:
    return Path(os.environ.get(LOG_ENV, "") or (Path.home() / ".momo" / "logs" / "terminal.log"))


class CommandLog:
    """An append-only local record of terminal commands."""

    def __init__(self, path: Path | None = None, max_bytes: int = MAX_BYTES) -> None:
        self.path = Path(path) if path is not None else default_path()
        self.max_bytes = max_bytes
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, entry: dict[str, object]) -> dict[str, object]:
        record = dict(entry)
        record.setdefault("at", datetime.now(tz=timezone.utc).isoformat())
        line = json.dumps(record, ensure_ascii=False, sort_keys=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        self._rotate()
        return record

    def _rotate(self) -> None:
        try:
            if self.path.stat().st_size <= self.max_bytes:
                return
        except OSError:
            return
        previous = self.path.with_name(self.path.name + ".1")
        try:
            os.replace(self.path, previous)
        except OSError:
            # A log that cannot be rotated still has to keep working.
            return

    def tail(self, limit: int = DEFAULT_LIMIT) -> list[dict[str, object]]:
        """The newest entries first, at most ``limit`` of them."""
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                lines = handle.readlines()
        except OSError:
            return []
        entries: list[dict[str, object]] = []
        for line in reversed(lines):
            text = line.strip()
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                entries.append(parsed)
            if len(entries) >= limit:
                break
        return entries


__all__ = ["CommandLog", "DEFAULT_LIMIT", "LOG_ENV", "MAX_BYTES", "default_path"]
