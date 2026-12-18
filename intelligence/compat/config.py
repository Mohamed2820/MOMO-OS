# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The container description, and every reason a start is refused.

This is a plan, written down precisely so the next phase is execution rather than
opinion. It does not start anything: ``start_plan`` returns the commands that would
be run, or raises with the reason they will not be.

Two decisions belong to the owner of the install and are honoured here rather than
assumed: the layer ships **off**, and it does not assume an Android image exists.
An image is downloaded at first use, with the owner's agreement, which is why a
spec without one is refused instead of invented.
"""
from __future__ import annotations

from dataclasses import dataclass

from intelligence.compat.probe import Capabilities

NAME = "momo-android"
MIN_MEMORY_MB = 512
MAX_MEMORY_MB = 8192
MIN_CPUS = 1
MAX_CPUS = 8
NETWORKS = ("nat",)
ARCH = "aarch64"
BINDERFS_PATH = "/dev/binderfs"


class ContainerError(RuntimeError):
    """Raised when a container cannot be described or would not be started."""


@dataclass(frozen=True)
class ContainerSpec:
    """Everything a start needs, and nothing it does not."""

    image: str = ""
    memory_mb: int = 2048
    cpus: int = 2
    shared_folder: str = ""
    network: str = "nat"
    android_enabled: bool = False
    name: str = NAME


def check(spec: ContainerSpec) -> list[str]:
    """Every problem with this spec, in the order a person would fix them."""
    problems: list[str] = []
    if not spec.name or "/" in spec.name or len(spec.name) > 40:
        problems.append("name")
    if not MIN_MEMORY_MB <= spec.memory_mb <= MAX_MEMORY_MB:
        problems.append("memory")
    if not MIN_CPUS <= spec.cpus <= MAX_CPUS:
        problems.append("cpus")
    if spec.network not in NETWORKS:
        problems.append("network")
    if spec.shared_folder and not spec.shared_folder.startswith("/"):
        problems.append("shared_folder")
    return problems


def render(spec: ContainerSpec) -> str:
    """The container configuration as text, one setting per line."""
    problems = check(spec)
    if problems:
        raise ContainerError("الإعداد فيه مشكلة: " + ", ".join(problems))
    lines = [
        f"lxc.uts.name = {spec.name}",
        f"lxc.arch = {ARCH}",
        # The container gets its own filesystem tree; the image is the root.
        f"lxc.rootfs.path = dir:{spec.image}",
        # Memory and cpu are capped by the kernel, not by the container's good will.
        f"lxc.cgroup2.memory.max = {spec.memory_mb}M",
        f"lxc.cgroup2.cpu.max = {spec.cpus * 100000} 100000",
        # Android needs binder and ashmem from the host kernel.
        "lxc.mount.entry = binder dev/binderfs/binder none bind,create=file 0 0",
        "lxc.mount.entry = /dev/binderfs dev/binderfs none bind,create=dir 0 0",
        "lxc.mount.entry = ashmem dev/ashmem none bind,create=file 0 0",
        # The network is NAT: the container reaches out, nothing reaches in.
        "lxc.net.0.type = veth",
        "lxc.net.0.link = lxcbr0",
        "lxc.net.0.flags = up",
        "lxc.net.0.ipv4.address = 10.0.3.0/24",
        "lxc.net.0.ipv4.gateway = auto",
    ]
    if spec.shared_folder:
        lines.append(f"lxc.mount.entry = {spec.shared_folder} shared none bind,create=dir 0 0")
    return "\n".join(lines) + "\n"


def start_plan(spec: ContainerSpec, capabilities: Capabilities) -> list[str]:
    """The commands a start would run, or the reason it will not."""
    if not spec.android_enabled:
        raise ContainerError(
            "الأندرويد مقفول. ده الاختيار الافتراضي: النظام بيشتغل كامل من غيره، "
            "والتشغيل بيحصل لما صاحب الجهاز يفعّله.")
    missing = [name for name in capabilities.missing]
    if missing:
        raise ContainerError("الكيرنل مش جاهز: ناقص " + ", ".join(missing))
    if not spec.image:
        raise ContainerError(
            "مفيش صورة أندرويد. الصورة بتتنزّل عند أول استخدام بموافقة صاحب الجهاز، "
            "مش بتيجي مع النظام.")
    problems = check(spec)
    if problems:
        raise ContainerError("الإعداد فيه مشكلة: " + ", ".join(problems))
    return [
        f"lxc-create -n {spec.name} -t none",
        f"lxc-start -n {spec.name}",
    ]


__all__ = ["ARCH", "BINDERFS_PATH", "ContainerError", "ContainerSpec", "MAX_CPUS",
           "MAX_MEMORY_MB", "MIN_CPUS", "MIN_MEMORY_MB", "NAME", "NETWORKS", "check",
           "render", "start_plan"]
