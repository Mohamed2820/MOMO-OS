# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Notifications: a short, local list of what happened on this device.

A system application posts a notice when something finishes or needs the person:
a command that ran too long, a message that arrived, a download that failed. The
list is bounded, lives in this process, and is never sent anywhere. A notice is
plain text: the interface puts it on the page as text, so a notice can never
become markup.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

MAX_NOTICES = 50
MAX_TEXT = 400
LEVELS = ("info", "warn", "error")


class NoticeError(RuntimeError):
    """Raised when a notice cannot be posted as asked."""


@dataclass(frozen=True)
class Notice:
    """One thing the person may want to know."""

    id: int
    source: str
    title: str
    body: str
    level: str
    at: str

    def as_json(self) -> dict[str, object]:
        return {"id": self.id, "source": self.source, "title": self.title,
                "body": self.body, "level": self.level, "at": self.at}


@dataclass
class NoticeService:
    """The notices this device has shown, newest first, bounded."""

    max_notices: int = MAX_NOTICES
    clock: object = field(default=time.time)
    _items: deque = field(default_factory=deque, repr=False)
    _next_id: int = 0

    def __post_init__(self) -> None:
        if self.max_notices < 1:
            raise NoticeError("a notice list needs room for at least one")

    def post(self, title: str, body: str = "", source: str = "system",
             level: str = "info") -> Notice:
        name = (title or "").strip()
        if not name:
            raise NoticeError("a notice needs a title")
        if len(name) > MAX_TEXT or len(body or "") > MAX_TEXT:
            raise NoticeError("that notice is too long")
        if level not in LEVELS:
            raise NoticeError("that level is not one this device uses")
        self._next_id += 1
        moment = datetime.fromtimestamp(self.clock(), tz=timezone.utc)
        notice = Notice(id=self._next_id, source=(source or "system")[:40], title=name,
                        body=(body or "").strip(), level=level, at=moment.isoformat())
        self._items.appendleft(notice)
        while len(self._items) > self.max_notices:
            self._items.pop()
        return notice

    def listing(self, limit: int = 20) -> list[Notice]:
        capped = max(1, min(int(limit), self.max_notices))
        return list(self._items)[:capped]

    def dismiss(self, notice_id: int) -> bool:
        for position, notice in enumerate(self._items):
            if notice.id == notice_id:
                del self._items[position]
                return True
        return False

    def clear(self) -> int:
        count = len(self._items)
        self._items.clear()
        return count

    def unread(self) -> int:
        return len(self._items)


__all__ = ["LEVELS", "MAX_NOTICES", "MAX_TEXT", "Notice", "NoticeError", "NoticeService"]
