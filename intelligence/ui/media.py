# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Photos and sound from the file area, and nothing else.

The media application shows what the person already has on the device. It reads
one folder tree, refuses anything that is not an image or an audio file by its
extension, never follows a symbolic link, and never serves a byte from outside
that tree. A file it will show is served with a content type it chose from a
short list, never one the file claims for itself.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from intelligence.ui.apps import AppError, FilesService

IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
AUDIO_TYPES = {
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
}
KINDS = {"image": IMAGE_TYPES, "audio": AUDIO_TYPES}
MAX_ENTRIES = 200
MAX_DEPTH = 4
MAX_SCANNED = 4000
MAX_SERVED_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class Media:
    """One image or one sound, as the grid shows it."""

    name: str
    path: str
    kind: str
    size: int

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "path": self.path, "kind": self.kind, "size": self.size}


class MediaService:
    """The media the person has, within the bounds this module sets."""

    def __init__(self, files: FilesService | None = None) -> None:
        self.files = files or FilesService()

    def listing(self, kind: str = "image") -> list[Media]:
        types = KINDS.get(kind)
        if types is None:
            raise AppError("unknown media kind")
        root = self.files.root.resolve()
        base_depth = len(root.parts)
        found: list[Media] = []
        scanned = 0
        for current, directories, names in os.walk(root, followlinks=False):
            depth = len(Path(current).parts) - base_depth
            if depth >= MAX_DEPTH:
                directories[:] = []
            directories[:] = [name for name in directories
                              if not os.path.islink(os.path.join(current, name))]
            for name in sorted(names):
                scanned += 1
                if scanned > MAX_SCANNED or len(found) >= MAX_ENTRIES:
                    return found
                full = os.path.join(current, name)
                if os.path.islink(full):
                    continue
                suffix = os.path.splitext(name)[1].lower()
                if suffix not in types:
                    continue
                try:
                    size = os.path.getsize(full)
                except OSError:
                    continue
                found.append(Media(name=name, path=os.path.relpath(full, root),
                                   kind=kind, size=size))
        return found

    def open(self, relative: str) -> tuple[Path, str, int]:
        """The file behind one media entry, and the type to serve it as."""
        if not relative or relative.startswith("/") or ".." in Path(relative).parts:
            raise AppError("only a relative path inside the media area is allowed")
        root = self.files.root.resolve()
        target = (root / relative).resolve()
        try:
            target.relative_to(root)
        except ValueError as error:
            raise AppError("that path is outside the media area") from error
        if target.is_symlink() or not target.is_file():
            raise FileNotFoundError(relative)
        suffix = target.suffix.lower()
        content_type = IMAGE_TYPES.get(suffix) or AUDIO_TYPES.get(suffix)
        if content_type is None:
            raise AppError("that file is not an image or a sound")
        size = target.stat().st_size
        if size > MAX_SERVED_BYTES:
            raise AppError("that file is too large to show")
        return target, content_type, size


__all__ = ["AUDIO_TYPES", "IMAGE_TYPES", "KINDS", "MAX_ENTRIES", "MAX_SERVED_BYTES", "Media",
           "MediaService"]
