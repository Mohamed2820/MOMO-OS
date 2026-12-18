# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The Waydroid images: pinned, checked, unpacked, and never claimed to run.

The manifest below is the only place these numbers live. Every part carries the
filename, the size, the sha256 and the official index it came from, so a pin can be
re-checked against the channel instead of trusted: ``verify_against_index`` reads the
published JSON and says whether the pin is still what the channel offers.

The pipeline is four steps and stops before the fifth:

1. **download** — over https, with the owner's explicit yes, and only when the bytes
   match the pinned sha256 (all of that is ``compat.image``);
2. **unpack** — exactly one member is taken out of each archive, its size is checked,
   and it is written 0600 into a 0700 folder; a member that is not the expected name
   is refused, so an archive cannot write where it likes;
3. **config** — the `waydroid.cfg` that would be written, including the software
   rendering fallback when the device has no supported GPU;
4. **assemble** — the commands that would build the rootfs, returned as a plan.

The fifth step, starting the container, is not here. It needs a device with a kernel
that passes the probe and root, and nothing in this module claims it happened.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from intelligence.compat.config import ContainerSpec
from intelligence.compat.image import ImagePlan
from intelligence.compat.image import download as download_image
from intelligence.compat.probe import Capabilities

INDEX_SYSTEM = "https://ota.waydro.id/system/lineage/waydroid_x86_64/VANILLA.json"
INDEX_VENDOR = "https://ota.waydro.id/vendor/waydroid_x86_64/MAINLINE.json"
MIRROR = "https://sourceforge.net/projects/waydroid/files/images"
ROOTFS_PATH = "/var/lib/waydroid/rootfs"
CONFIG_NAME = "waydroid.cfg"
FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_INDEX_BYTES = 4 * 1024 * 1024


class WaydroidError(RuntimeError):
    """Raised when an image cannot be pinned, unpacked or described."""


@dataclass(frozen=True)
class Part:
    """One published archive, and the image inside it."""

    kind: str
    filename: str
    bytes: int
    sha256: str
    index: str
    url: str
    inner: str
    inner_bytes: int
    # The .datetime of the index entry this pin was taken from, so a re-pin can say
    # which entry it used instead of trusting an array's order.
    published: int = 0

    def plan(self) -> ImagePlan:
        return ImagePlan(url=self.url, sha256=self.sha256, bytes=self.bytes,
                         name=self.filename)

    def as_json(self) -> dict[str, object]:
        return {"kind": self.kind, "filename": self.filename, "bytes": self.bytes,
                "sha256": self.sha256, "index": self.index, "url": self.url,
                "inner": self.inner, "inner_bytes": self.inner_bytes,
                "published": self.published}


# Pinned from the official channels. The system pin is the newest the VANILLA index
# published when this was written; `verify_against_index` is what keeps it honest.
PINNED: tuple[Part, ...] = (
    Part(kind="system",
         filename="lineage-20.0-20260927-VANILLA-waydroid_x86_64-system.zip",
         bytes=847449341,
         sha256="053552725bf4ae25e2d3f7e6f1947203294aa9d73dc17fe1f3abe646e5d3bd8a",
         index=INDEX_SYSTEM,
         url="https://sourceforge.net/projects/waydroid/files/images/system/lineage/"
             "waydroid_x86_64/lineage-20.0-20260927-VANILLA-waydroid_x86_64-system.zip/download",
         inner="system.img",
         inner_bytes=1827717120,
         published=1790539062),
    Part(kind="vendor",
         filename="lineage-20.0-20261022-MAINLINE-waydroid_x86_64-vendor.zip",
         bytes=189818691,
         sha256="91663c337013145208b6c533d7e1fa2a915a9864ddc8fc56966f40cd759648ac",
         index=INDEX_VENDOR,
         url="https://sourceforge.net/projects/waydroid/files/images/vendor/"
             "waydroid_x86_64/lineage-20.0-20261022-MAINLINE-waydroid_x86_64-vendor.zip/download",
         inner="vendor.img",
         inner_bytes=562388992,
         published=1792667170),
)


def part(kind: str) -> Part:
    """The pinned part of this kind, or a refusal naming what is pinned."""
    for item in PINNED:
        if item.kind == kind:
            return item
    raise WaydroidError("مفيش صورة متسجّلة بالنوع ده: " + ", ".join(p.kind for p in PINNED))


def newest(stream) -> tuple[dict[str, object], int]:
    """The entry with the greatest .datetime, whatever order the array is in.

    The published arrays have been seen newest-first and not; a re-pin must not
    depend on either. Returns the entry and the .datetime that chose it.
    """
    raw = stream.read(MAX_INDEX_BYTES)
    close = getattr(stream, "close", None)
    if callable(close):
        close()
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as error:
        raise WaydroidError("فهرس الصور مش مقروء") from error
    entries = parsed.get("response") if isinstance(parsed, dict) else None
    if not isinstance(entries, list):
        raise WaydroidError("فهرس الصور مش بالشكل المتوقع")
    best: tuple[dict[str, object], int] | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            moment = int(entry.get("datetime") or -1)
        except (TypeError, ValueError):
            continue
        if moment < 0:
            continue
        if best is None or moment > best[1]:
            best = (entry, moment)
    if best is None:
        raise WaydroidError("الفهرس مفيهوش أي إصدار")
    return best


def verify_against_index(item: Part, opener: Callable[[str], object] | None = None) -> bool:
    """Is this pin still what the official channel publishes?"""
    from urllib.request import urlopen

    stream = (opener or urlopen)(item.index)
    try:
        raw = stream.read(MAX_INDEX_BYTES)
    finally:
        close = getattr(stream, "close", None)
        if callable(close):
            close()
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as error:
        raise WaydroidError("فهرس الصور مش مقروء") from error
    entries = parsed.get("response") if isinstance(parsed, dict) else None
    if not isinstance(entries, list):
        raise WaydroidError("فهرس الصور مش بالشكل المتوقع")
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("filename")) != item.filename:
            continue
        return (int(entry.get("size") or -1) == item.bytes
                and str(entry.get("id") or "").lower() == item.sha256.lower())
    return False


def unpack(item: Part, archive: Path, destination: Path) -> Path:
    """Take exactly one image out of one archive, checked, and write it privately."""
    source = Path(archive)
    if not source.is_file():
        raise WaydroidError("الأرشيف مش موجود")
    try:
        with zipfile.ZipFile(source) as bundle:
            names = bundle.namelist()
            if item.inner not in names:
                raise WaydroidError("الأرشيف مفيهوش " + item.inner)
            for name in names:
                # An archive is not allowed to write anywhere but the one member we
                # asked for: no paths, no parents, no absolute names.
                if name != item.inner:
                    continue
                info = bundle.getinfo(name)
                if info.file_size != item.inner_bytes:
                    raise WaydroidError("حجم " + item.inner + " مش زي المتسجل")
                target = Path(destination) / item.inner
                temporary = target.with_name(target.name + ".part")
                try:
                    Path(destination).mkdir(parents=True, exist_ok=True)
                    os.chmod(destination, DIR_MODE)
                    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                                         FILE_MODE)
                    written = 0
                    try:
                        with bundle.open(name) as handle:
                            while True:
                                chunk = handle.read(1024 * 1024)
                                if not chunk:
                                    break
                                written += len(chunk)
                                if written > item.inner_bytes:
                                    raise WaydroidError("الصورة أكبر من حجمها المتسجل")
                                os.write(descriptor, chunk)
                    finally:
                        os.close(descriptor)
                    if written != item.inner_bytes:
                        raise WaydroidError("الصورة أصغر من حجمها المتسجل")
                    os.chmod(temporary, FILE_MODE)
                    os.replace(temporary, target)
                    os.chmod(target, FILE_MODE)
                except OSError as error:
                    _forget(temporary)
                    raise WaydroidError(f"مش قادر أفك الصورة: {error}") from error
                except WaydroidError:
                    _forget(temporary)
                    raise
                return target
    except zipfile.BadZipFile as error:
        raise WaydroidError("الأرشيف تالف") from error
    raise WaydroidError("الأرشيف مفيهوش " + item.inner)


def config_text(system_image: Path, vendor_image: Path, rootfs: str = ROOTFS_PATH,
                gpu: bool = False) -> str:
    """The configuration a real install would write, including the GPU fallback."""
    lines = [
        "[waydroid]",
        f"system_path = {system_image}",
        f"vendor_path = {vendor_image}",
        f"rootfs = {rootfs}",
        "arch = x86_64",
    ]
    if not gpu:
        # Said on purpose: without a supported GPU the container renders in software.
        lines.append("properties = ro.hardware.egl=swiftshader,ro.hardware.gralloc=default")
    return "\n".join(lines) + "\n"


def assemble_plan(system_image: Path, vendor_image: Path, rootfs: str = ROOTFS_PATH) -> list[str]:
    """The commands that would build the rootfs. They are a plan, not a run."""
    return [
        f"mkdir -p {rootfs}",
        f"mount -o loop,ro {system_image} /mnt/waydroid-system",
        f"cp -a /mnt/waydroid-system/. {rootfs}/",
        "umount /mnt/waydroid-system",
        f"mount -o loop,ro {vendor_image} /mnt/waydroid-vendor",
        f"cp -a /mnt/waydroid-vendor/. {rootfs}/",
        "umount /mnt/waydroid-vendor",
    ]


def install(root: Path, spec: ContainerSpec, capabilities: Capabilities,
            approved: bool = False, opener: Callable[[str], object] | None = None,
            gpu: bool = False) -> dict[str, object]:
    """Fetch, check, unpack and describe. Stop there.

    The gates come first and in this order: the owner's yes, the layer being on, and
    the kernel being able to carry it. Only then does a byte move.
    """
    if approved is not True:
        raise WaydroidError("تنزيل صور أندرويد محتاج موافقة صاحب الجهاز")
    if not spec.android_enabled:
        raise WaydroidError("أندرويد مقفول، مفيش تنزيل وهو مقفول")
    if capabilities.missing:
        raise WaydroidError("الكيرنل ناقص " + ", ".join(capabilities.missing))
    folder = Path(root)
    downloads = folder / "downloads"
    images = folder / "images"
    written: dict[str, str] = {}
    for item in PINNED:
        archive = download_image(item.plan(), root=downloads, approved=True, opener=opener)
        written[item.kind] = str(unpack(item, archive, images))
    system_image = Path(written["system"])
    vendor_image = Path(written["vendor"])
    config = config_text(system_image, vendor_image, rootfs=str(folder / "rootfs"), gpu=gpu)
    config_path = folder / CONFIG_NAME
    try:
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder, DIR_MODE)
        descriptor = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
        try:
            os.write(descriptor, config.encode("utf-8"))
        finally:
            os.close(descriptor)
        os.chmod(config_path, FILE_MODE)
    except OSError as error:
        raise WaydroidError(f"مش قادر أكتب الإعداد: {error}") from error
    return {"system": str(system_image), "vendor": str(vendor_image),
            "config": str(config_path),
            "plan": assemble_plan(system_image, vendor_image, str(folder / "rootfs"))}


def assemble_unprivileged(system_image: Path, vendor_image: Path,
                          rootfs: Path) -> dict[str, object]:
    """Build the rootfs from the two images without root, using ``debugfs``.

    A loop mount needs root. Reading an ext4 image does not: ``debugfs -R rdump``
    copies the tree out as the invoking user, which is enough to have a real rootfs
    on disk in a sandbox or a CI runner.

    It is not enough for a boot: file ownership inside the image is not restored
    without root, and Android expects it. So the result says so instead of pretending
    the tree is ready to boot.
    """
    for tool in ("debugfs",):
        if shutil.which(tool) is None:
            raise WaydroidError(f"{tool} مش موجود على الجهاز، مفيش تجميع من غير root")
    for image in (system_image, vendor_image):
        if not Path(image).is_file():
            raise WaydroidError(f"الصورة مش موجودة: {image}")
    target = Path(rootfs)
    try:
        target.mkdir(parents=True, exist_ok=True)
        os.chmod(target, DIR_MODE)
    except OSError as error:
        raise WaydroidError(f"مش قادر أجهّز مكان الـrootfs: {error}") from error
    for image in (system_image, vendor_image):
        try:
            finished = subprocess.run(["debugfs", "-R", f"rdump / {target}", str(image)],
                                      capture_output=True, timeout=1800, shell=False,
                                      check=False)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise WaydroidError(f"مش قادر أقرأ الصورة: {error}") from error
        if finished.returncode != 0:
            tail = (finished.stderr or b"").decode("utf-8", "replace")[-400:]
            raise WaydroidError("فك الصورة فشل: " + tail.strip())
    # rdump touches the mode of the folder it writes into; the folder stays private.
    try:
        os.chmod(target, DIR_MODE)
    except OSError as error:
        raise WaydroidError(f"مش قادر أقفل صلاحيات الـrootfs: {error}") from error
    entries = 0
    for _root, _dirs, files in os.walk(target):
        entries += len(files)
    if entries == 0:
        raise WaydroidError("الـrootfs طلع فاضي")
    return {"rootfs": str(target), "files": entries, "owner_preserved": False,
            "note": "الملكية جوه الصورة مش بتترجع من غير root، فالتجميع ده مش إقلاع"}


def _forget(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


__all__ = ["CONFIG_NAME", "INDEX_SYSTEM", "INDEX_VENDOR", "MIRROR", "PINNED", "Part",
           "ROOTFS_PATH", "WaydroidError", "assemble_plan", "assemble_unprivileged",
           "config_text", "install", "newest", "part", "unpack", "verify_against_index"]
