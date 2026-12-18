# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""A calendar that lives on this device: what the person wrote, and nothing else.

An event is a title, a start on the person's own clock, and how long it lasts. The
file sits in the private area (0600) and nothing here reads another calendar or
sends anything anywhere. A start is stored exactly as the person typed it, on their
own wall clock, so an event never moves because this device guessed a zone wrong.

A calendar that cannot be read is reported as unreadable rather than treated as
empty: an empty list would be a lie the next write would make permanent.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DEFAULT_ROOT = Path.home() / ".momo"
CALENDAR_NAME = "calendar.json"
ROOT_ENV = "MOMO_CALENDAR_ROOT"
FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_EVENTS = 200
MAX_TITLE = 120
MAX_PLACE = 120
MIN_MINUTES = 5
MAX_MINUTES = 24 * 60
START_FORMAT = "%Y-%m-%dT%H:%M"


class CalendarError(RuntimeError):
    """Raised when an event cannot be stored as asked."""


@dataclass(frozen=True)
class Event:
    """One thing the person wrote down."""

    id: int
    title: str
    start: str
    minutes: int
    place: str

    def as_json(self) -> dict[str, object]:
        return {"id": self.id, "title": self.title, "start": self.start,
                "minutes": self.minutes, "place": self.place}


class CalendarService:
    """The person's own events, in one private local file."""

    def __init__(self, root: Path | None = None) -> None:
        chosen = root or Path(os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT)
        self.root = Path(chosen).expanduser()

    def listing(self) -> list[Event]:
        """Every event, earliest first."""
        return sorted(self._read(), key=lambda event: (event.start, event.id))

    def add(self, title: str, start: str, minutes: int = 60, place: str = "") -> Event:
        name = (title or "").strip()
        if not name:
            raise CalendarError("الموعد محتاج عنوان")
        if len(name) > MAX_TITLE:
            raise CalendarError("العنوان طويل أوي")
        where = (place or "").strip()
        if len(where) > MAX_PLACE:
            raise CalendarError("المكان طويل أوي")
        moment = _moment(start)
        length = _minutes(minutes)
        events = self._read()
        if len(events) >= MAX_EVENTS:
            raise CalendarError("التقويم مليان، امسح موعد الأول")
        event = Event(id=max((item.id for item in events), default=0) + 1, title=name,
                      start=moment, minutes=length, place=where)
        events.append(event)
        self._write(events)
        return event

    def remove(self, event_id: int) -> bool:
        events = self._read()
        kept = [event for event in events if event.id != event_id]
        if len(kept) == len(events):
            return False
        self._write(kept)
        return True

    def clear(self) -> int:
        events = self._read()
        if events:
            self._write([])
        return len(events)

    def _path(self) -> Path:
        return self.root / CALENDAR_NAME

    def _read(self) -> list[Event]:
        path = self._path()
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as error:
            raise CalendarError(f"مش قادر أقرأ التقويم: {error}") from error
        try:
            parsed = json.loads(raw)
        except ValueError as error:
            raise CalendarError("ملف التقويم مش مقروء، ومش هكتب فوقه") from error
        items = parsed.get("events") if isinstance(parsed, dict) else None
        if not isinstance(items, list):
            raise CalendarError("ملف التقويم مش مقروء، ومش هكتب فوقه")
        events: list[Event] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                events.append(Event(id=int(item["id"]), title=str(item["title"]),
                                    start=str(item["start"]), minutes=int(item["minutes"]),
                                    place=str(item.get("place") or "")))
            except (KeyError, TypeError, ValueError):
                continue
        return events

    def _write(self, events: list[Event]) -> None:
        path = self._path()
        payload = {"events": [event.as_json() for event in events]}
        temporary = path.with_name(path.name + ".new")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(path.parent, DIR_MODE)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, json.dumps(payload, ensure_ascii=False,
                                                sort_keys=True).encode("utf-8"))
            finally:
                os.close(descriptor)
            os.replace(temporary, path)
            os.chmod(path, FILE_MODE)
        except OSError as error:
            raise CalendarError(f"مش قادر أحفظ التقويم: {error}") from error
        if path.stat().st_mode & 0o077:
            raise CalendarError("ملف التقويم مقروء من مستخدمين تانيين")


def _moment(value: object) -> str:
    text = str(value or "").strip()
    try:
        datetime.strptime(text, START_FORMAT)
    except ValueError as error:
        raise CalendarError("وقت البداية لازم يكون زي 2026-12-15T09:30") from error
    return text


def _minutes(value: object) -> int:
    try:
        length = int(value)
    except (TypeError, ValueError) as error:
        raise CalendarError("المدة لازم تكون بالدقايق") from error
    if not MIN_MINUTES <= length <= MAX_MINUTES:
        raise CalendarError("المدة لازم تكون بين 5 دقايق ويوم")
    return length


__all__ = ["CALENDAR_NAME", "CalendarError", "CalendarService", "Event", "MAX_EVENTS",
           "MAX_MINUTES", "MAX_PLACE", "MAX_TITLE", "MIN_MINUTES", "START_FORMAT"]
