# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The Android layer's state, as the person is allowed to see it.

This service holds three facts and refuses to invent a fourth:

- whether the layer is on, which ships off;
- whether the owner approved an image source, which is a plan and not a download;
- what the kernel can actually give a container, read from the probe.

It does not download anything and does not start anything. The screen that shows
this state says exactly that: the layer is off, this kernel is missing these pieces,
there is no image yet, and the download is not wired up. A page that says less than
that would be lying to the person holding the phone.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from intelligence.compat.config import ContainerError, ContainerSpec, start_plan
from intelligence.compat.image import ImageError, ImagePlan
from intelligence.compat.image import check as check_image
from intelligence.compat.image import download as download_image
from intelligence.compat.probe import Capabilities, inspect, read_facts

DEFAULT_ROOT = Path.home() / ".momo"
STATE_NAME = "android.json"
ROOT_ENV = "MOMO_ANDROID_ROOT"
FILE_MODE = 0o600
DIR_MODE = 0o700


class AndroidError(RuntimeError):
    """Raised when the layer's state cannot be read or changed as asked."""


@dataclass(frozen=True)
class AndroidState:
    """What the person sees, and what is true."""

    enabled: bool
    source: ImagePlan | None
    capabilities: Capabilities
    image: str | None = None

    def as_json(self) -> dict[str, object]:
        spec = ContainerSpec(android_enabled=self.enabled, image="")
        reasons: list[str] = []
        if not self.enabled:
            reasons.append("off")
        reasons.extend(self.capabilities.missing)
        if self.source is None:
            reasons.append("no_source")
        return {
            "enabled": self.enabled,
            "source": self.source.as_json() if self.source else None,
            "image": self.image,
            "capabilities": self.capabilities.as_json(),
            "reasons": reasons,
            "can_start": False,
            "start_problem": self._start_problem(spec),
        }

    def _start_problem(self, spec: ContainerSpec) -> str:
        """The sentence a start would fail with, asked of the code that decides."""
        try:
            start_plan(ContainerSpec(android_enabled=self.enabled,
                                     image="downloaded" if self.source else ""),
                       self.capabilities)
        except ContainerError as error:
            return str(error)
        return "الصورة لسه ما اتنزّلتش"


class AndroidService:
    """The layer's state on this device, in one private local file."""

    def __init__(self, root: Path | None = None, facts: object = None) -> None:
        chosen = root or Path(os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT)
        self.root = Path(chosen).expanduser()
        # Facts can be handed in, so a test can describe a host that has everything
        # without pretending this one does.
        self.facts = facts
        # Where a downloaded image would live, beside this state file.
        self.image_root = self.root / "images"

    def state(self) -> AndroidState:
        stored = self._read()
        image = stored.get("image")
        return AndroidState(enabled=bool(stored.get("enabled")),
                            source=_plan(stored.get("source")),
                            capabilities=inspect(self.facts if self.facts is not None
                                                 else read_facts()),
                            image=image if isinstance(image, str) and image else None)

    def set_enabled(self, enabled: bool) -> AndroidState:
        """Turn the layer on or off. On is refused when this host cannot carry it."""
        state = self.state()
        if enabled and state.capabilities.missing:
            raise AndroidError("مش قادر أفعّل أندرويد: الكيرنل ناقص "
                               + ", ".join(state.capabilities.missing))
        stored = self._read()
        stored["enabled"] = bool(enabled)
        self._write(stored)
        return self.state()

    def approve_source(self, url: str, sha256: str, name: str = "android.img",
                       size: int = 0) -> AndroidState:
        """Record the owner's agreement to one image source. Downloading is separate."""
        plan = ImagePlan(url=(url or "").strip(), sha256=(sha256 or "").strip().lower(),
                         bytes=size, name=(name or "android.img").strip())
        problems = check_image(plan)
        if problems:
            raise AndroidError("مصدر الصورة فيه مشكلة: " + ", ".join(sorted(set(problems))))
        stored = self._read()
        stored["source"] = plan.as_json()
        self._write(stored)
        return self.state()

    def download(self, approved: bool = False, opener=None) -> AndroidState:
        """Fetch the recorded image, once the owner says yes here and now.

        Every gate is checked before a byte moves: the owner's yes, the layer being
        on, the kernel being ready, and a recorded source. The download itself is
        hashed and verified by ``compat.image``; this method only records where the
        image landed.
        """
        state = self.state()
        if approved is not True:
            raise AndroidError("تنزيل الصورة محتاج موافقة صاحب الجهاز على التنزيل نفسه، "
                               "مش على تسجيل المصدر")
        if not state.enabled:
            raise AndroidError("أندرويد مقفول، مفيش تنزيل وهو مقفول")
        if state.capabilities.missing:
            raise AndroidError("مش هينفع أشغّل الحاجة بعد التنزيل: الكيرنل ناقص "
                               + ", ".join(state.capabilities.missing))
        if state.source is None:
            raise AndroidError("مفيش مصدر مسجّل، سجّل المصدر الأول")
        try:
            path = download_image(state.source, root=self.image_root, approved=True,
                                  opener=opener)
        except ImageError as error:
            raise AndroidError(str(error)) from error
        stored = self._read()
        stored["image"] = str(path)
        self._write(stored)
        return self.state()

    def forget_source(self) -> AndroidState:
        stored = self._read()
        stored.pop("source", None)
        self._write(stored)
        return self.state()

    def _path(self) -> Path:
        return self.root / STATE_NAME

    def _read(self) -> dict[str, object]:
        path = self._path()
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as error:
            raise AndroidError(f"مش قادر أقرأ حالة أندرويد: {error}") from error
        try:
            parsed = json.loads(raw)
        except ValueError as error:
            raise AndroidError("ملف حالة أندرويد مش مقروء، ومش هكتب فوقه") from error
        return parsed if isinstance(parsed, dict) else {}

    def _write(self, data: dict[str, object]) -> None:
        path = self._path()
        temporary = path.with_name(path.name + ".new")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(path.parent, DIR_MODE)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, json.dumps(data, ensure_ascii=False,
                                                sort_keys=True).encode("utf-8"))
            finally:
                os.close(descriptor)
            os.replace(temporary, path)
            os.chmod(path, FILE_MODE)
        except OSError as error:
            raise AndroidError(f"مش قادر أحفظ حالة أندرويد: {error}") from error
        if path.stat().st_mode & 0o077:
            raise AndroidError("ملف حالة أندرويد مقروء من مستخدمين تانيين")


def _plan(stored: object) -> ImagePlan | None:
    if not isinstance(stored, dict):
        return None
    try:
        return ImagePlan(url=str(stored.get("url") or ""),
                         sha256=str(stored.get("sha256") or ""),
                         bytes=int(stored.get("bytes") or 0),
                         name=str(stored.get("name") or "android.img"))
    except (TypeError, ValueError):
        return None


__all__ = ["AndroidError", "AndroidService", "AndroidState", "STATE_NAME"]
