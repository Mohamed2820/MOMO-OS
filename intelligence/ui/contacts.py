# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The person's contacts, on this device: a name and how to reach it.

Nothing here reads the phone's address book, asks a server to look a number up, or
sends anything anywhere. A contact is a name, a phone number, an email address and
a note, kept in one private local file (0600 in a 0700 folder) and bounded.

The same rules as the calendar: a file that cannot be read is reported as
unreadable and is never treated as empty, a single malformed entry is skipped
instead of taking the list down, and a write that cannot be made private is
refused rather than left readable by another user on the device.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

DEFAULT_ROOT = Path.home() / ".momo"
CONTACTS_NAME = "contacts.json"
ROOT_ENV = "MOMO_CONTACTS_ROOT"
FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_CONTACTS = 300
MAX_NAME = 120
MAX_PHONE = 32
MAX_EMAIL = 120
MAX_NOTE = 200
PHONE_ALLOWED = re.compile(r"^\+?[0-9][0-9 ()\-]*$")
EMAIL_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ContactsError(RuntimeError):
    """Raised when a contact cannot be stored as asked."""


@dataclass(frozen=True)
class Contact:
    """One person the owner keeps a way to reach."""

    id: int
    name: str
    phone: str
    email: str
    note: str

    def as_json(self) -> dict[str, object]:
        return {"id": self.id, "name": self.name, "phone": self.phone,
                "email": self.email, "note": self.note}


class ContactsService:
    """The owner's contacts, in one private local file."""

    def __init__(self, root: Path | None = None) -> None:
        chosen = root or Path(os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT)
        self.root = Path(chosen).expanduser()

    def listing(self) -> list[Contact]:
        """Every contact, by name."""
        return sorted(self._read(), key=lambda contact: (contact.name, contact.id))

    def search(self, query: str, limit: int = 20) -> list[Contact]:
        """Contacts whose name, number or address contains what was typed."""
        needle = (query or "").strip().lower()
        if not needle or len(needle) > MAX_NAME:
            return []
        capped = max(1, min(int(limit), MAX_CONTACTS))
        hits = [contact for contact in self.listing()
                if needle in contact.name.lower() or needle in contact.phone.lower()
                or needle in contact.email.lower()]
        return hits[:capped]

    def add(self, name: str, phone: str = "", email: str = "", note: str = "") -> Contact:
        title = (name or "").strip()
        if not title:
            raise ContactsError("جهة الاتصال محتاجة اسم")
        if len(title) > MAX_NAME:
            raise ContactsError("الاسم طويل أوي")
        number = (phone or "").strip()
        if number:
            if len(number) > MAX_PHONE or not PHONE_ALLOWED.match(number):
                raise ContactsError("رقم التليفون مش مفهوم")
            if sum(character.isdigit() for character in number) < 3:
                raise ContactsError("رقم التليفون قصير أوي")
        address = (email or "").strip()
        if address:
            if len(address) > MAX_EMAIL or not EMAIL_SHAPE.match(address):
                raise ContactsError("الإيميل مش مكتوب صح")
        text = (note or "").strip()
        if len(text) > MAX_NOTE:
            raise ContactsError("الملاحظة طويلة أوي")
        contacts = self._read()
        if len(contacts) >= MAX_CONTACTS:
            raise ContactsError("دفتر الأسماء مليان، امسح جهة الأول")
        contact = Contact(id=max((item.id for item in contacts), default=0) + 1,
                          name=title, phone=number, email=address, note=text)
        contacts.append(contact)
        self._write(contacts)
        return contact

    def remove(self, contact_id: int) -> bool:
        contacts = self._read()
        kept = [contact for contact in contacts if contact.id != contact_id]
        if len(kept) == len(contacts):
            return False
        self._write(kept)
        return True

    def _path(self) -> Path:
        return self.root / CONTACTS_NAME

    def _read(self) -> list[Contact]:
        path = self._path()
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as error:
            raise ContactsError(f"مش قادر أقرأ دفتر الأسماء: {error}") from error
        try:
            parsed = json.loads(raw)
        except ValueError as error:
            raise ContactsError("ملف دفتر الأسماء مش مقروء، ومش هكتب فوقه") from error
        items = parsed.get("contacts") if isinstance(parsed, dict) else None
        if not isinstance(items, list):
            raise ContactsError("ملف دفتر الأسماء مش مقروء، ومش هكتب فوقه")
        contacts: list[Contact] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                contacts.append(Contact(id=int(item["id"]), name=str(item["name"]),
                                        phone=str(item.get("phone") or ""),
                                        email=str(item.get("email") or ""),
                                        note=str(item.get("note") or "")))
            except (KeyError, TypeError, ValueError):
                continue
        return contacts

    def _write(self, contacts: list[Contact]) -> None:
        path = self._path()
        payload = {"contacts": [contact.as_json() for contact in contacts]}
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
            raise ContactsError(f"مش قادر أحفظ دفتر الأسماء: {error}") from error
        if path.stat().st_mode & 0o077:
            raise ContactsError("ملف دفتر الأسماء مقروء من مستخدمين تانيين")


__all__ = ["CONTACTS_NAME", "Contact", "ContactsError", "ContactsService", "MAX_CONTACTS",
           "MAX_EMAIL", "MAX_NAME", "MAX_NOTE", "MAX_PHONE"]
