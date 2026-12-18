# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""An Android image: described, verified, and downloaded only with a yes.

The image is not part of the system. It is fetched at first use, once the owner of
the install says yes, and it is checked against a hash that came with the plan
before it is allowed to become the image a container would boot.

So this module refuses more than it does:

- no approval, no download: ``approved`` is a required argument and defaults to
  false, and nothing here collects that answer from a person;
- https only, a sha256 that is a real digest, a name that is a name and not a path,
  and a size inside the cap;
- the bytes land in a temporary file, are hashed while they arrive, and only a
  matching file is renamed into place; anything else is deleted and reported.

Nothing in this module starts a container, mounts anything, or asks the network for
anything until a caller passes ``approved=True``.
"""
from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

DEFAULT_ROOT = Path.home() / ".momo" / "android"
ROOT_ENV = "MOMO_IMAGE_ROOT"
FILE_MODE = 0o600
DIR_MODE = 0o700
CHUNK = 1024 * 1024
MAX_IMAGE_BYTES = 4 * 1024 * 1024 * 1024
MIN_IMAGE_BYTES = 64 * 1024 * 1024
SHA256 = re.compile(r"^[0-9a-f]{64}$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


class ImageError(RuntimeError):
    """Raised when an image cannot be described, verified or downloaded."""


@dataclass(frozen=True)
class ImagePlan:
    """Where the image comes from, and what it must be when it arrives."""

    url: str
    sha256: str
    bytes: int = 0
    name: str = "android.img"

    def as_json(self) -> dict[str, object]:
        return {"url": self.url, "sha256": self.sha256, "bytes": self.bytes,
                "name": self.name}


def check(plan: ImagePlan) -> list[str]:
    """Every problem with this plan, in the order a person would fix them."""
    problems: list[str] = []
    parts = urlsplit(plan.url or "")
    if parts.scheme != "https" or not parts.netloc:
        problems.append("url")
    if not SHA256.match((plan.sha256 or "").lower()):
        problems.append("sha256")
    if not NAME.match(plan.name or ""):
        problems.append("name")
    if plan.bytes and not MIN_IMAGE_BYTES <= plan.bytes <= MAX_IMAGE_BYTES:
        problems.append("bytes")
    if plan.bytes > MAX_IMAGE_BYTES:
        problems.append("bytes")
    return problems


def download(plan: ImagePlan, root: Path | None = None, approved: bool = False,
             opener: Callable[[str], object] | None = None) -> Path:
    """Fetch the image once the owner said yes, and only then."""
    if approved is not True:
        raise ImageError(
            "تنزيل صورة أندرويد محتاج موافقة صاحب الجهاز. الصورة مش بتيجي مع النظام، "
            "ومحدش بينزّلها من غير ما يسأله.")
    problems = check(plan)
    if problems:
        raise ImageError("خطة الصورة فيها مشكلة: " + ", ".join(sorted(set(problems))))
    folder = Path(root or os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT).expanduser()
    target = folder / plan.name
    temporary = folder / (plan.name + ".part")
    digest = hashlib.sha256()
    written = 0
    try:
        folder.mkdir(parents=True, exist_ok=True)
        os.chmod(folder, DIR_MODE)
        stream = (opener or urlopen)(plan.url)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
        try:
            while True:
                chunk = stream.read(CHUNK)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_IMAGE_BYTES or (plan.bytes and written > plan.bytes):
                    raise ImageError("الصورة أكبر من الحجم اللي في الخطة")
                digest.update(chunk)
                os.write(descriptor, chunk)
        finally:
            os.close(descriptor)
            close = getattr(stream, "close", None)
            if callable(close):
                close()
    except ImageError:
        _forget(temporary)
        raise
    except OSError as error:
        _forget(temporary)
        raise ImageError(f"مش قادر أنزّل الصورة: {error}") from error
    if written == 0:
        _forget(temporary)
        raise ImageError("الصورة اللي وصلت فاضية")
    if digest.hexdigest() != plan.sha256.lower():
        _forget(temporary)
        raise ImageError("الصورة اللي وصلت مش مطابقة للبصمة، اترمت")
    try:
        os.chmod(temporary, FILE_MODE)
        os.replace(temporary, target)
        os.chmod(target, FILE_MODE)
    except OSError as error:
        _forget(temporary)
        raise ImageError(f"مش قادر أحفظ الصورة: {error}") from error
    if target.stat().st_mode & 0o077:
        raise ImageError("الصورة مقروءة من مستخدمين تانيين")
    return target


def verify(path: Path, plan: ImagePlan) -> bool:
    """Does this file already match the plan?"""
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as handle:
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == plan.sha256.lower()


def _forget(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


__all__ = ["CHUNK", "DEFAULT_ROOT", "ImageError", "ImagePlan", "MAX_IMAGE_BYTES",
           "MIN_IMAGE_BYTES", "ROOT_ENV", "check", "download", "verify"]
