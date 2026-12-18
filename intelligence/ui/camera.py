# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The camera: a still the owner took, written where the gallery already looks.

The page asks the browser for the camera, draws one frame, and sends it here as a
data URL. Nothing else is accepted: the payload must be a base64 JPEG or PNG whose
first bytes really are that format, it must be under the size cap, and the file
name is made from this device's clock, never from anything the caller sent.

A capture lands in the same folder the gallery reads, with mode 0600, so the photo
the owner just took is the photo the owner can see and nothing else.
"""
from __future__ import annotations

import base64
import binascii
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DEFAULT_ROOT = Path.home() / ".momo" / "files"
ROOT_ENV = "MOMO_CAMERA_ROOT"
FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_CAPTURE_BYTES = 8 * 1024 * 1024
MAX_CAPTURES = 500
PREFIX = "camera-"
# The bytes each format really starts with, so a claim in the header is not enough.
MAGIC = {"jpeg": b"\xff\xd8\xff", "png": b"\x89PNG\r\n\x1a\n"}
SUFFIX = {"jpeg": ".jpg", "png": ".png"}


class CameraError(RuntimeError):
    """Raised when a capture cannot be stored as asked."""


@dataclass(frozen=True)
class Photo:
    """One still, as the camera page and the gallery see it."""

    name: str
    size: int
    kind: str

    def as_json(self) -> dict[str, object]:
        return {"name": self.name, "size": self.size, "kind": self.kind}


class CameraService:
    """Stills taken on this device, in the folder the gallery already reads."""

    def __init__(self, root: Path | None = None, max_captures: int = MAX_CAPTURES) -> None:
        chosen = root or Path(os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT)
        self.root = Path(chosen).expanduser()
        self.max_captures = max_captures

    def listing(self, limit: int = 20) -> list[Photo]:
        """The newest stills first."""
        found: list[Photo] = []
        try:
            names = sorted(self.root.iterdir(), key=lambda item: item.name, reverse=True)
        except FileNotFoundError:
            return []
        except OSError as error:
            raise CameraError(f"مش قادر أقرأ مجلد الكاميرا: {error}") from error
        for path in names:
            suffix = path.suffix.lower()
            kind = next((name for name, ending in SUFFIX.items() if ending == suffix), None)
            if kind is None or not path.name.startswith(PREFIX) or not path.is_file():
                continue
            found.append(Photo(name=path.name, size=path.stat().st_size, kind=kind))
            if len(found) >= max(1, int(limit)):
                break
        return found

    def capture(self, data: object) -> Photo:
        """Store one still from a data URL, or say why not."""
        payload = _decode(data)
        kind = _kind(data)
        if len(payload) > MAX_CAPTURE_BYTES:
            raise CameraError("الصورة كبيرة أوي")
        if not payload:
            raise CameraError("الصورة فاضية")
        if not payload.startswith(MAGIC[kind]):
            raise CameraError("اللي وصل مش صورة بالصيغة اللي قالت عليها")
        if len(self.listing(limit=self.max_captures + 1)) >= self.max_captures:
            raise CameraError("مجلد الكاميرا مليان، امسح صور الأول")
        name = self._free_name(kind)
        self._write(name, payload)
        return Photo(name=name, size=len(payload), kind=kind)

    def _free_name(self, kind: str) -> str:
        moment = datetime.fromtimestamp(time.time()).strftime("%Y%m%d-%H%M%S")
        base = f"{PREFIX}{moment}"
        candidate = base + SUFFIX[kind]
        counter = 1
        while (self.root / candidate).exists():
            counter += 1
            candidate = f"{base}-{counter}{SUFFIX[kind]}"
        return candidate

    def _write(self, name: str, payload: bytes) -> None:
        path = self.root / name
        temporary = path.with_name(path.name + ".new")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(path.parent, DIR_MODE)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, payload)
            finally:
                os.close(descriptor)
            os.replace(temporary, path)
            os.chmod(path, FILE_MODE)
        except OSError as error:
            raise CameraError(f"مش قادر أحفظ الصورة: {error}") from error
        if path.stat().st_mode & 0o077:
            raise CameraError("الصورة مقروءة من مستخدمين تانيين")


def _kind(data: object) -> str:
    if not isinstance(data, str):
        raise CameraError("الصورة مش مفهومة")
    header, _, _ = data.partition(",")
    if not header.startswith("data:image/"):
        raise CameraError("الصورة مش مفهومة")
    subtype = header[len("data:image/"):].split(";")[0].strip().lower()
    if subtype not in MAGIC:
        raise CameraError("الصيغة دي مش مدعومة، JPEG أو PNG بس")
    return subtype


def _decode(data: object) -> bytes:
    _kind(data)
    header, _, encoded = str(data).partition(",")
    if "base64" not in header:
        raise CameraError("الصورة مش مفهومة")
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as error:
        raise CameraError("الصورة مش مفهومة") from error


__all__ = ["CameraError", "CameraService", "MAX_CAPTURE_BYTES", "MAX_CAPTURES", "MAGIC",
           "PREFIX", "Photo", "SUFFIX"]
