# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The first system applications: files and clock, with no writes.

Both services answer from this host and refuse anything outside the box they
were given:

- ``FilesService`` lists one directory tree, never follows a symbolic link out
  of it, never returns more than ``MAX_ENTRIES`` entries, and offers no write,
  rename or delete at all. A read-only file browser is useful and is the whole
  of what the first version promises.
- ``clock_state`` reports the host's authoritative time in UTC, the zone the
  device says it is in, and the offset, so the interface can show a real time
  and keep it right without trusting the browser's clock.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_ENTRIES = 500
DEFAULT_ROOT = Path.home() / ".momo" / "files"
ROOT_ENV = "MOMO_FILES_ROOT"
ZONE_ENV = "MOMO_TIMEZONE"


class AppError(RuntimeError):
    """Raised when a request would leave the box an application owns."""


@dataclass(frozen=True)
class Entry:
    name: str
    kind: str
    size: int
    modified: str

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "kind": self.kind, "size": self.size,
                "modified": self.modified}


class FilesService:
    """A read-only view of one directory tree."""

    def __init__(self, root: Path | None = None) -> None:
        chosen = root or Path(os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT)
        self.root = chosen.expanduser()
        self.root.mkdir(parents=True, exist_ok=True)
        self._resolved = self.root.resolve()

    def resolve(self, relative: str) -> Path:
        """The real path of one entry, or AppError when it leaves the file area."""
        return self._resolve(relative)

    def _resolve(self, relative: str) -> Path:
        if relative.startswith("/") or ".." in Path(relative).parts:
            raise AppError("only a relative path inside the file area is allowed")
        target = (self._resolved / relative).resolve()
        try:
            target.relative_to(self._resolved)
        except ValueError as error:
            raise AppError("that path is outside the file area") from error
        return target

    def listing(self, relative: str = "") -> list[Entry]:
        target = self._resolve(relative)
        if not target.exists():
            raise FileNotFoundError(relative or ".")
        if not target.is_dir():
            raise AppError("not a directory")
        entries: list[Entry] = []
        for child in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name)):
            if child.is_symlink():
                # A link is shown as a link and never followed: following it
                # would be a way out of the box this service was given.
                entries.append(Entry(child.name, "link", 0, ""))
            elif child.is_dir():
                entries.append(Entry(child.name, "dir", 0, _modified(child)))
            elif child.is_file():
                entries.append(Entry(child.name, "file", child.stat().st_size, _modified(child)))
            if len(entries) >= MAX_ENTRIES:
                break
        return entries


def _modified(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
    except OSError:
        return ""


def resolve_zone(name: str | None = None) -> ZoneInfo:
    """The zone the device says it is in, or UTC when it names none we know."""
    candidate = (name or os.environ.get(ZONE_ENV, "") or "").strip()
    if not candidate:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(candidate)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def clock_state(now: float | None = None, zone: str | None = None) -> dict[str, object]:
    """Authoritative time from this host, and the zone it should be shown in."""
    moment = datetime.fromtimestamp(now if now is not None else time.time(), tz=timezone.utc)
    chosen = resolve_zone(zone)
    local = moment.astimezone(chosen)
    return {
        "utc": moment.isoformat(),
        "epoch": int(moment.timestamp()),
        "zone": str(chosen),
        "offset_seconds": int(local.utcoffset().total_seconds()) if local.utcoffset() else 0,
        "local": local.isoformat(),
    }


__all__ = ["AppError", "Entry", "FilesService", "MAX_ENTRIES", "clock_state", "resolve_zone"]
