# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""What this device actually is, read from the device itself.

The settings screen says true things about the machine: how much room the file
area uses and how much is left, which network interfaces exist and whether they
are up, and whether the battery is charging. Every number comes from a file or a
system call on this host, and nothing here opens a connection or sends a byte.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MAX_WALK_ENTRIES = 20000
NET_ROOT = Path("/sys/class/net")
POWER_ROOT = Path("/sys/class/power_supply")
MIB = 1024 * 1024


@dataclass(frozen=True)
class Storage:
    """The file area, and the disk it sits on."""

    used_bytes: int
    files: int
    free_bytes: int
    total_bytes: int

    def as_json(self) -> dict[str, object]:
        return {"used_bytes": self.used_bytes, "files": self.files,
                "free_bytes": self.free_bytes, "total_bytes": self.total_bytes,
                "used_mib": round(self.used_bytes / MIB, 1),
                "free_mib": round(self.free_bytes / MIB, 1)}


@dataclass(frozen=True)
class Interface:
    """One network interface, as the kernel describes it."""

    name: str
    up: bool
    loopback: bool

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "up": self.up, "loopback": self.loopback}


def storage(root: Path, max_entries: int = MAX_WALK_ENTRIES) -> Storage:
    """How much room the file area takes, counted within a bound."""
    used = 0
    files = 0
    seen = 0
    base = Path(root)
    for current, directories, names in os.walk(base, followlinks=False):
        directories[:] = [name for name in directories
                          if not os.path.islink(os.path.join(current, name))]
        for name in names:
            seen += 1
            if seen > max_entries:
                break
            full = os.path.join(current, name)
            if os.path.islink(full):
                continue
            try:
                used += os.path.getsize(full)
            except OSError:
                continue
            files += 1
        if seen > max_entries:
            break
    try:
        stats = os.statvfs(base)
        free = stats.f_bavail * stats.f_frsize
        total = stats.f_blocks * stats.f_frsize
    except OSError:
        free = 0
        total = 0
    return Storage(used_bytes=used, files=files, free_bytes=free, total_bytes=total)


def interfaces(root: Path = NET_ROOT) -> list[Interface]:
    """The interfaces the kernel lists, and whether each one is up."""
    found: list[Interface] = []
    try:
        names = sorted(root.iterdir())
    except OSError:
        return found
    for entry in names:
        name = entry.name
        try:
            state = (entry / "operstate").read_text(encoding="utf-8").strip()
        except OSError:
            state = "unknown"
        found.append(Interface(name=name, up=state in {"up", "unknown"},
                               loopback=name == "lo"))
    return found


def battery(root: Path = POWER_ROOT) -> dict[str, object]:
    """The battery, when this device has one the kernel reports."""
    try:
        supplies = sorted(root.iterdir())
    except OSError:
        return {"present": False}
    for entry in supplies:
        try:
            kind = (entry / "type").read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if kind != "battery":
            continue
        capacity = _read_int(entry / "capacity")
        status = ""
        try:
            status = (entry / "status").read_text(encoding="utf-8").strip()
        except OSError:
            status = ""
        return {"present": True, "percent": capacity, "status": status}
    return {"present": False}


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def device_state(files_root: Path) -> dict[str, object]:
    """Everything the settings screen may say about this device."""
    return {"storage": storage(files_root).as_json(),
            "interfaces": [item.as_json() for item in interfaces()],
            "battery": battery()}


__all__ = ["Interface", "Storage", "battery", "device_state", "interfaces", "storage"]
