# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""What this host can actually give a container, read from facts and not assumed.

Every fact this module uses is a file or a lookup that can be handed in, so the
answers can be tested on a machine that has none of them. Nothing here mounts
anything, loads a module or needs root: it reads, and it reports.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

# The pieces an Android container needs on a Linux host, in the order they matter.
REQUIRED = ("binderfs", "ashmem", "loop", "cgroups", "lxc")


@dataclass(frozen=True)
class Facts:
    """The raw facts, as strings, so a test can supply any machine it likes."""

    filesystems: str = ""
    misc: str = ""
    cgroup_entries: tuple[str, ...] = ()
    loop_control: bool = False
    lxc: str | None = None
    wayland: str | None = None


@dataclass(frozen=True)
class Capabilities:
    """What is there, what is missing, and what that means for a start."""

    binderfs: bool
    ashmem: bool
    loop: bool
    cgroups: bool
    lxc: bool
    wayland: bool
    missing: tuple[str, ...] = field(default=())

    @property
    def ready(self) -> bool:
        return not self.missing

    def as_json(self) -> dict[str, object]:
        return {"binderfs": self.binderfs, "ashmem": self.ashmem, "loop": self.loop,
                "cgroups": self.cgroups, "lxc": self.lxc, "wayland": self.wayland,
                "missing": list(self.missing), "ready": self.ready}


def read_facts(root: Path | str = "/") -> Facts:
    """Read this host's facts. A file that cannot be read counts as absent."""
    base = Path(root)

    def text(relative: str) -> str:
        try:
            return (base / relative.lstrip("/")).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    cgroup_dir = base / "sys/fs/cgroup"
    try:
        entries = tuple(sorted(entry.name for entry in cgroup_dir.iterdir()))
    except OSError:
        entries = ()
    return Facts(
        filesystems=text("proc/filesystems"),
        misc=text("proc/misc"),
        cgroup_entries=entries,
        loop_control=(base / "dev/loop-control").exists(),
        lxc=shutil.which("lxc-start"),
        wayland=os.environ.get("WAYLAND_DISPLAY") or None,
    )


def inspect(facts: Facts) -> Capabilities:
    """Turn facts into a verdict, with the missing pieces named."""
    filesystems = {line.split()[-1] for line in facts.filesystems.splitlines() if line.strip()}
    misc = {line.split()[-1] for line in facts.misc.splitlines() if line.strip()}
    binderfs = "binderfs" in filesystems or "binder" in misc
    ashmem = "ashmem" in misc or "ashmem" in filesystems
    cgroups = bool(facts.cgroup_entries) and (
        "cgroup.controllers" in facts.cgroup_entries
        or "cgroup.subtree_control" in facts.cgroup_entries
        or ("memory" in facts.cgroup_entries and "cpu" in facts.cgroup_entries)
    )
    capabilities = {
        "binderfs": binderfs,
        "ashmem": ashmem,
        "loop": facts.loop_control,
        "cgroups": cgroups,
        "lxc": bool(facts.lxc),
    }
    missing = tuple(name for name in REQUIRED if not capabilities[name])
    return Capabilities(binderfs=binderfs, ashmem=ashmem, loop=facts.loop_control,
                        cgroups=cgroups, lxc=bool(facts.lxc),
                        wayland=bool(facts.wayland), missing=missing)


__all__ = ["Capabilities", "Facts", "REQUIRED", "inspect", "read_facts"]
