# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The installer: it finds a package, checks it, and stages it. It installs nothing.

Installing an Android package is the platform's job, and this device does not have
that layer yet. So this module does exactly two honest things: it lists the `.apk`
files the owner already has, and it copies one into a private staging folder after
checking that the file really is a zip archive (an Android package is one) and that
it is under the size cap. Nothing here claims an install happened, and the page
says so in words.

The staging folder is 0700 and each staged file is 0600, so a package waiting to be
installed is not readable by another user on the device.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from intelligence.ui.apps import AppError, FilesService

DEFAULT_STAGING = Path.home() / ".momo" / "install"
STAGING_ENV = "MOMO_INSTALL_ROOT"
FILE_MODE = 0o600
DIR_MODE = 0o700
SUFFIX = ".apk"
MAX_PACKAGES = 100
MAX_DEPTH = 3
MAX_SCANNED = 4000
MAX_PACKAGE_BYTES = 300 * 1024 * 1024
# An Android package is a zip archive, and a zip archive starts with this.
ZIP_MAGIC = b"PK\x03\x04"


class InstallerError(RuntimeError):
    """Raised when a package cannot be listed or staged as asked."""


@dataclass(frozen=True)
class Package:
    """One package file the owner has, as the page lists it."""

    name: str
    path: str
    size: int

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "path": self.path, "size": self.size}


@dataclass(frozen=True)
class Staged:
    """One package copied into the private staging folder."""

    name: str
    size: int

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "size": self.size}


class InstallerService:
    """Packages found, and packages staged. Never an install."""

    def __init__(self, files: FilesService | None = None,
                 staging: Path | None = None) -> None:
        self.files = files or FilesService()
        chosen = staging or Path(os.environ.get(STAGING_ENV, "") or DEFAULT_STAGING)
        self.staging = Path(chosen).expanduser()

    def listing(self) -> list[Package]:
        """Every `.apk` under the file area, within the bounds this module sets."""
        root = self.files.root.resolve()
        base_depth = len(root.parts)
        staging = self.staging.resolve()
        found: list[Package] = []
        scanned = 0
        for current, directories, names in os.walk(root, followlinks=False):
            depth = len(Path(current).parts) - base_depth
            if depth >= MAX_DEPTH:
                directories[:] = []
            # The staging folder is never a place to look for packages: if someone
            # points it inside the file area, a staged copy would list itself.
            directories[:] = [name for name in directories
                              if Path(current).joinpath(name).resolve() != staging]
            directories[:] = [name for name in directories
                              if not os.path.islink(os.path.join(current, name))]
            for name in sorted(names):
                scanned += 1
                if scanned > MAX_SCANNED or len(found) >= MAX_PACKAGES:
                    return found
                if not name.lower().endswith(SUFFIX):
                    continue
                full = os.path.join(current, name)
                if os.path.islink(full):
                    continue
                path = Path(full)
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                found.append(Package(name=name, path=str(path.relative_to(root)), size=size))
        return found

    def staged(self) -> list[Staged]:
        """What is waiting in the staging folder."""
        try:
            names = sorted(self.staging.iterdir(), key=lambda item: item.name)
        except FileNotFoundError:
            return []
        except OSError as error:
            raise InstallerError(f"مش قادر أقرأ مجلد التجهيز: {error}") from error
        waiting: list[Staged] = []
        for path in names:
            if path.suffix.lower() != SUFFIX or not path.is_file() or path.is_symlink():
                continue
            waiting.append(Staged(name=path.name, size=path.stat().st_size))
        return waiting

    def stage(self, relative: object) -> Staged:
        """Copy one package into the private staging folder, after checking it."""
        name = str(relative or "").strip()
        if not name:
            raise InstallerError("اختار ملف الأول")
        try:
            source = self.files.resolve(name)
        except AppError as error:
            raise InstallerError("الملف ده مش جوه مجلد ملفاتك") from error
        if not source.is_file() or source.is_symlink():
            raise InstallerError("الملف ده مش موجود")
        if source.suffix.lower() != SUFFIX:
            raise InstallerError("ده مش ملف تطبيق (apk)")
        size = source.stat().st_size
        if size <= 0:
            raise InstallerError("الملف فاضي")
        if size > MAX_PACKAGE_BYTES:
            raise InstallerError("الملف أكبر من المسموح")
        try:
            with source.open("rb") as handle:
                head = handle.read(len(ZIP_MAGIC))
        except OSError as error:
            raise InstallerError(f"مش قادر أقرأ الملف: {error}") from error
        if head != ZIP_MAGIC:
            raise InstallerError("الملف مش أرشيف تطبيق سليم")
        target = self.staging / source.name
        temporary = target.with_name(target.name + ".new")
        try:
            self.staging.mkdir(parents=True, exist_ok=True)
            os.chmod(self.staging, DIR_MODE)
            shutil.copyfile(source, temporary)
            os.chmod(temporary, FILE_MODE)
            os.replace(temporary, target)
            os.chmod(target, FILE_MODE)
        except OSError as error:
            raise InstallerError(f"مش قادر أجهّز الملف: {error}") from error
        if target.stat().st_mode & 0o077:
            raise InstallerError("الملف المجهّز مقروء من مستخدمين تانيين")
        return Staged(name=target.name, size=target.stat().st_size)


__all__ = ["DIR_MODE", "FILE_MODE", "InstallerError", "InstallerService", "MAX_PACKAGE_BYTES",
           "MAX_PACKAGES", "Package", "Staged", "ZIP_MAGIC"]
