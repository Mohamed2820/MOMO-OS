# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The home screen: the applications, and one search over what is on the device.

Search is local and bounded. It looks in two places and nowhere else:

- the system applications, by their Arabic name, their English name and a few
  keywords a person might type;
- the file area this device owns, by file name, never following a symbolic link
  and never leaving that folder.

There is no network here and no index to keep in sync: a query walks the folder
as far as a fixed depth and a fixed number of entries, and returns what it found.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from intelligence.ui.apps import FilesService

MAX_QUERY = 120
MAX_RESULTS = 20
MAX_SCANNED = 4000
MAX_DEPTH = 4


@dataclass(frozen=True)
class Application:
    """One system application, as the launcher shows it."""

    id: str
    name: str
    href: str
    description: str
    keywords: tuple[str, ...]

    def matches(self, query: str) -> bool:
        needle = query.strip().lower()
        if not needle:
            return False
        haystack = [self.id, self.name, self.description, *self.keywords]
        return any(needle in item.lower() for item in haystack)

    def as_json(self) -> dict[str, object]:
        return {"id": self.id, "name": self.name, "href": self.href,
                "description": self.description}


APPLICATIONS: tuple[Application, ...] = (
    Application("files", "الملفات", "/files", "ملفات الجهاز ومجلداتها",
                ("files", "file manager", "مستندات", "ملف")),
    Application("clock", "الوقت", "/clock", "الوقت والتاريخ والمنطقة",
                ("clock", "time", "date", "ساعة", "تاريخ")),
    Application("browser", "المتصفح", "/browser", "قراءة صفحات الويب",
                ("browser", "web", "internet", "نت", "إنترنت", "تصفح")),
    Application("terminal", "التيرمينال", "/terminal", "شل معزول بأوامر تحت موافقتك",
                ("terminal", "shell", "console", "أوامر", "شل")),
    Application("settings", "الإعدادات", "/settings", "الموديل والمفتاح والمنطقة",
                ("settings", "preferences", "إعداد", "ضبط", "مفتاح")),
    Application("calendar", "التقويم", "/calendar", "مواعيدك على جهازك",
                ("calendar", "events", "تقويم", "مواعيد", "موعد")),
    Application("contacts", "جهات الاتصال", "/contacts", "دفتر أسماء على جهازك",
                ("contacts", "phone", "address book", "أسماء", "جهات", "تليفون")),
    Application("camera", "الكاميرا", "/camera", "صور من كاميرا الجهاز",
                ("camera", "photo", "picture", "كاميرا", "صور", "صورة")),
    Application("calculator", "الحاسبة", "/calculator", "حساب من غير تنفيذ كود",
                ("calculator", "math", "حاسبة", "حساب", "جمع", "ضرب")),
    Application("notes", "الملاحظات", "/notes", "ملاحظاتك على جهازك",
                ("notes", "notepad", "ملاحظات", "ملاحظة", "مذكرة")),
    Application("music", "الموسيقى", "/music", "مشغّل لملفاتك الصوتية",
                ("music", "player", "audio", "موسيقى", "أغاني", "مشغل")),
    Application("install", "مثبّت التطبيقات", "/install", "تجهيز ملفات التطبيقات",
                ("install", "apk", "مثبت", "تثبيت", "تطبيقات")),
    Application("android", "أندرويد", "/android", "طبقة أندرويد اختيارية ومقفولة",
                ("android", "compat", "waydroid", "أندرويد", "توافق")),
)


@dataclass(frozen=True)
class Hit:
    """One search result: an application, or a file."""

    kind: str
    name: str
    detail: str
    href: str

    def as_json(self) -> dict[str, object]:
        return {"kind": self.kind, "name": self.name, "detail": self.detail, "href": self.href}


class HomeService:
    """The launcher's two answers: what is installed, and what matches."""

    def __init__(self, files: FilesService | None = None,
                 applications: tuple[Application, ...] = APPLICATIONS) -> None:
        self.files = files or FilesService()
        self.applications = applications

    def apps(self) -> list[Application]:
        return list(self.applications)

    def search(self, query: str, limit: int = 10) -> list[Hit]:
        """Applications first, then files, within the bounds this module sets."""
        text = (query or "").strip()
        if not text or len(text) > MAX_QUERY:
            return []
        capped = max(1, min(int(limit), MAX_RESULTS))
        hits: list[Hit] = [Hit("app", app.name, app.description, app.href)
                           for app in self.applications if app.matches(text)]
        if len(hits) < capped:
            hits.extend(self._search_files(text, capped - len(hits)))
        return hits[:capped]

    def _search_files(self, query: str, remaining: int) -> list[Hit]:
        needle = query.lower()
        root = self.files.root.resolve()
        found: list[Hit] = []
        scanned = 0
        base_depth = len(root.parts)
        for current, directories, names in os.walk(root, followlinks=False):
            depth = len(Path(current).parts) - base_depth
            if depth >= MAX_DEPTH:
                directories[:] = []
            # A link is never followed, and a link is never listed as a file.
            directories[:] = [name for name in directories
                              if not os.path.islink(os.path.join(current, name))]
            for name in names:
                scanned += 1
                if scanned > MAX_SCANNED:
                    return found
                if os.path.islink(os.path.join(current, name)):
                    continue
                if needle in name.lower():
                    relative = os.path.relpath(os.path.join(current, name), root)
                    found.append(Hit("file", name, relative, "/files"))
                    if len(found) >= remaining:
                        return found
        return found


__all__ = ["APPLICATIONS", "Application", "Hit", "HomeService", "MAX_DEPTH",
           "MAX_QUERY", "MAX_RESULTS", "MAX_SCANNED"]
