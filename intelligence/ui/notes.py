# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Notes: what the owner wrote, on this device, and nothing else.

A note is a title and a body, kept in one private local file (0600 in a 0700
folder) and bounded. The same rules as the calendar and the contacts: a file that
cannot be read is reported as unreadable and never treated as empty, one malformed
entry is skipped instead of taking the list down, and a write that cannot be made
private is refused.

Nothing here syncs, and nothing here leaves the device. A note is plain text: the
page puts it on screen as text, so a note can never become markup.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

DEFAULT_ROOT = Path.home() / ".momo"
NOTES_NAME = "notes.json"
ROOT_ENV = "MOMO_NOTES_ROOT"
FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_NOTES = 200
MAX_TITLE = 120
# The interface reads an eight-kilobyte body, and a note travels inside one.
MAX_BODY_TEXT = 2000


class NotesError(RuntimeError):
    """Raised when a note cannot be stored as asked."""


@dataclass(frozen=True)
class Note:
    """One thing the owner wrote down."""

    id: int
    title: str
    body: str
    updated: str

    def as_json(self) -> dict[str, object]:
        return {"id": self.id, "title": self.title, "body": self.body,
                "updated": self.updated}


class NotesService:
    """The owner's notes, in one private local file, newest first."""

    def __init__(self, root: Path | None = None, clock: object = time.time) -> None:
        chosen = root or Path(os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT)
        self.root = Path(chosen).expanduser()
        self.clock = clock

    def listing(self) -> list[Note]:
        """Every note, most recently written first."""
        return sorted(self._read(), key=lambda note: (note.updated, note.id), reverse=True)

    def search(self, query: str, limit: int = 20) -> list[Note]:
        """Notes whose title or body contains what was typed."""
        needle = (query or "").strip().lower()
        if not needle or len(needle) > MAX_TITLE:
            return []
        capped = max(1, min(int(limit), MAX_NOTES))
        hits = [note for note in self.listing()
                if needle in note.title.lower() or needle in note.body.lower()]
        return hits[:capped]

    def save(self, title: str, body: str = "", note_id: int | None = None) -> Note:
        """Write a new note, or replace the one that was asked for."""
        name = (title or "").strip()
        if not name:
            raise NotesError("الملاحظة محتاجة عنوان")
        if len(name) > MAX_TITLE:
            raise NotesError("العنوان طويل أوي")
        text = (body or "").strip()
        if len(text) > MAX_BODY_TEXT:
            raise NotesError("نص الملاحظة طويل أوي")
        notes = self._read()
        moment = datetime.fromtimestamp(self.clock()).isoformat()
        if note_id is None:
            if len(notes) >= MAX_NOTES:
                raise NotesError("الملاحظات مليانة، امسح واحدة الأول")
            note = Note(id=max((item.id for item in notes), default=0) + 1,
                        title=name, body=text, updated=moment)
            notes.append(note)
        else:
            replaced = [item for item in notes if item.id == note_id]
            if not replaced:
                raise NotesError("الملاحظة دي مش موجودة")
            note = Note(id=note_id, title=name, body=text, updated=moment)
            notes = [note if item.id == note_id else item for item in notes]
        self._write(notes)
        return note

    def remove(self, note_id: int) -> bool:
        notes = self._read()
        kept = [note for note in notes if note.id != note_id]
        if len(kept) == len(notes):
            return False
        self._write(kept)
        return True

    def _path(self) -> Path:
        return self.root / NOTES_NAME

    def _read(self) -> list[Note]:
        path = self._path()
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as error:
            raise NotesError(f"مش قادر أقرأ الملاحظات: {error}") from error
        try:
            parsed = json.loads(raw)
        except ValueError as error:
            raise NotesError("ملف الملاحظات مش مقروء، ومش هكتب فوقه") from error
        items = parsed.get("notes") if isinstance(parsed, dict) else None
        if not isinstance(items, list):
            raise NotesError("ملف الملاحظات مش مقروء، ومش هكتب فوقه")
        notes: list[Note] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                notes.append(Note(id=int(item["id"]), title=str(item["title"]),
                                  body=str(item.get("body") or ""),
                                  updated=str(item.get("updated") or "")))
            except (KeyError, TypeError, ValueError):
                continue
        return notes

    def _write(self, notes: list[Note]) -> None:
        path = self._path()
        payload = {"notes": [note.as_json() for note in notes]}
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
            raise NotesError(f"مش قادر أحفظ الملاحظات: {error}") from error
        if path.stat().st_mode & 0o077:
            raise NotesError("ملف الملاحظات مقروء من مستخدمين تانيين")


__all__ = ["MAX_BODY_TEXT", "MAX_NOTES", "MAX_TITLE", "NOTES_NAME", "Note", "NotesError",
           "NotesService"]
