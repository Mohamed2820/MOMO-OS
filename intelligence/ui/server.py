# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Serve the MOMO interface on loopback, and nowhere else.

Why a local web UI rather than a native toolkit:

- it runs on the resources a mid-range phone has: one Python process, no
  framework build step, plain HTML and CSS;
- it can be built and tested here, today, with nothing but the standard library,
  so the interface is proven before an Android shell exists;
- Arabic RTL is native to HTML and CSS, and the same page serves the desktop
  and convergence view;
- the WebView shell that shows it on the phone is a thin layer added later, and
  the interface does not change when it arrives.

The server binds ``127.0.0.1`` only. It refuses any other address, so the
interface is never reachable from the network, and it sends a content security
policy that forbids inline script, inline style and any external origin.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from intelligence.mail.imap import CONNECT, READ, SIGN_IN, MailConnectionError
from intelligence.mail.service import MailService
from intelligence.mail.store import MailError
from intelligence.net.fetch import FetchRefused
from intelligence.terminal.service import TerminalService
from intelligence.ui.android import AndroidError, AndroidService
from intelligence.ui.apps import AppError, FilesService, clock_state
from intelligence.ui.browser import Browser
from intelligence.ui.calculator import CalculatorError
from intelligence.ui.calculator import evaluate as calculate
from intelligence.ui.calendar import CalendarError, CalendarService
from intelligence.ui.camera import CameraError, CameraService
from intelligence.ui.contacts import ContactsError, ContactsService
from intelligence.ui.device import device_state
from intelligence.ui.home import HomeService
from intelligence.ui.installer import InstallerError, InstallerService
from intelligence.ui.media import MediaService
from intelligence.ui.notes import NotesError, NotesService
from intelligence.ui.notices import MAX_TEXT, NoticeError, NoticeService
from intelligence.ui.settings import SettingsError, SettingsService

ASSETS = Path(__file__).resolve().parent / "assets"
LOOPBACK = "127.0.0.1"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
        "media-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}
PAGES = {"/": "index.html", "/files": "files.html", "/clock": "clock.html",
         "/browser": "browser.html", "/terminal": "terminal.html",
         "/settings": "settings.html", "/mail": "mail.html", "/media": "media.html",
         "/notices": "notices.html", "/calendar": "calendar.html",
         "/contacts": "contacts.html", "/camera": "camera.html", "/calculator": "calculator.html", "/notes": "notes.html", "/music": "music.html", "/install": "install.html", "/android": "android.html"}
MAX_BODY = 8192
# A still arrives as a base64 data URL, so this one route reads more than a form.
MAX_CAPTURE_BODY = 12 * 1024 * 1024
# A person sees one fixed sentence per failure, never a library's or a server's own
# words: the reason for a refusal is not the person's business, and it can leak.
MAIL_REASONS = {
    SIGN_IN: "فشل الدخول",
    CONNECT: "مش قادر أوصل للسيرفر",
    READ: "مش قادر أقرأ الصندوق",
    "account": "مش قادر أتعامل مع الحساب",
}
# A notice says what happened in the person's own words. It carries nothing a
# library said: a reason can name a host, a path or a key.
NOTICE_TERMINAL = "terminal"
NOTICE_MAIL = "mail"


def notice_for_terminal(result: dict[str, object]) -> dict[str, str] | None:
    """What the person should hear about a command that just finished, if anything."""
    status = result.get("status")
    if status == "ran":
        if result.get("timed_out") is True:
            return {"title": "الأمر اتوقف",
                    "body": "أخد وقت أطول من المسموح، فاتوقف قبل ما يخلص.",
                    "level": "warn"}
        code = result.get("exit_code")
        if isinstance(code, int) and code != 0:
            return {"title": "الأمر خلص بخطأ", "body": f"خرج بكود {code}.", "level": "warn"}
        return None
    if status in {"error", "unavailable"}:
        return {"title": "التيرمنال ما قدرش ينفّذ الأمر",
                "body": str(result.get("reason") or ""), "level": "error"}
    return None


def notice_for_mail_failure(code: str) -> dict[str, str]:
    """One fixed sentence per mail failure: the same one the page already shows."""
    return {"title": "البريد ما اتحدّثش",
            "body": MAIL_REASONS.get(code, MAIL_REASONS["account"]),
            "level": "warn"}


CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


def _text(value: object) -> str | None:
    """A form value as text, or None when the field was not sent at all."""
    return value if isinstance(value, str) else None


class UiUnavailable(RuntimeError):
    """Raised when the interface cannot be served under these rules."""


@dataclass
class UiState:
    """What the status panel is allowed to say about this host."""

    runtime: str = "idle"
    tool_execution: str = "disabled"
    provider: str = ""
    model: str = ""
    sandbox: dict[str, object] = field(default_factory=dict)

    def as_json(self) -> dict[str, object]:
        return {
            "runtime": self.runtime,
            "tool_execution": self.tool_execution,
            "provider": self.provider,
            "model": self.model,
            "sandbox": self.sandbox,
        }


class _Handler(BaseHTTPRequestHandler):
    server_version = "MOMOUi/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        # The interface logs nothing: a request line can carry user data.
        return

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: HTTPStatus, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, CONTENT_TYPES[".json"])

    def do_GET(self) -> None:  # noqa: N802 - stdlib signature
        parsed = urlsplit(self.path)
        route = parsed.path
        query = parse_qs(parsed.query)
        if route == "/api/status":
            self._json(HTTPStatus.OK, self.server.state.as_json())
            return
        if route == "/api/clock":
            self._json(HTTPStatus.OK, clock_state(zone=query.get("zone", [None])[0]))
            return
        if route == "/api/browse":
            address = query.get("url", [""])[0]
            if not address:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "no_address"})
                return
            try:
                page = self.server.browser.navigate(address)
            except FetchRefused as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "detail": str(error)})
                return
            self._json(HTTPStatus.OK, {"url": page.url, "title": page.title,
                                       "text": page.text, "truncated": page.truncated})
            return
        if route == "/api/history":
            self._json(HTTPStatus.OK,
                       {"history": [visit.as_json() for visit in self.server.browser.history]})
            return
        if route == "/api/notices":
            try:
                limit = int(query.get("limit", ["20"])[0])
            except ValueError:
                limit = 20
            notices = self.server.notices.listing(limit)
            self._json(HTTPStatus.OK, {"notices": [notice.as_json() for notice in notices],
                                       "count": self.server.notices.unread()})
            return
        if route == "/api/device":
            self._json(HTTPStatus.OK, device_state(self.server.files.root))
            return
        if route == "/api/media/list":
            kind = query.get("kind", ["image"])[0]
            try:
                items = self.server.media.listing(kind)
            except AppError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"kind": kind, "items": [item.as_json() for item in items]})
            return
        if route == "/media/file":
            relative = query.get("path", [""])[0]
            try:
                target, content_type, size = self.server.media.open(relative)
            except FileNotFoundError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            except AppError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._send_file(target, content_type, size)
            return
        if route == "/api/calendar":
            try:
                events = self.server.calendar.listing()
            except CalendarError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"events": [event.as_json() for event in events],
                                       "count": len(events)})
            return
        if route == "/api/camera":
            try:
                photos = self.server.camera.listing()
            except CameraError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"photos": [photo.as_json() for photo in photos],
                                       "count": len(photos)})
            return
        if route == "/api/android":
            try:
                state = self.server.android.state()
            except AndroidError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, state.as_json())
            return
        if route == "/api/installer":
            try:
                packages = self.server.installer.listing()
                staged = self.server.installer.staged()
            except InstallerError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"packages": [item.as_json() for item in packages],
                                       "staged": [item.as_json() for item in staged]})
            return
        if route == "/api/notes":
            query = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
            try:
                notes = self.server.notes.search(query) if query else self.server.notes.listing()
            except NotesError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"notes": [note.as_json() for note in notes],
                                       "count": len(notes)})
            return
        if route == "/api/contacts":
            query = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
            try:
                contacts = (self.server.contacts.search(query) if query
                            else self.server.contacts.listing())
            except ContactsError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"contacts": [contact.as_json() for contact in contacts],
                                       "count": len(contacts)})
            return
        if route == "/api/mail/accounts":
            try:
                accounts = [account.as_json() for account in self.server.mail.accounts()]
            except MailError:
                self._json(HTTPStatus.BAD_REQUEST,
                           {"error": "account", "reason": MAIL_REASONS["account"]})
                return
            self._json(HTTPStatus.OK, {"accounts": accounts})
            return
        if route == "/api/home/apps":
            self._json(HTTPStatus.OK,
                       {"apps": [app.as_json() for app in self.server.home.apps()]})
            return
        if route == "/api/home/search":
            text = query.get("q", [""])[0]
            try:
                limit = int(query.get("limit", ["10"])[0])
            except ValueError:
                limit = 10
            self._json(HTTPStatus.OK,
                       {"results": [hit.as_json() for hit in self.server.home.search(text, limit)]})
            return
        if route == "/api/settings/state":
            try:
                self._json(HTTPStatus.OK, self.server.settings.state().as_json())
            except SettingsError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "detail": str(error)})
            return
        if route == "/api/terminal/state":
            self._json(HTTPStatus.OK, self.server.terminal.state())
            return
        if route == "/api/terminal/log":
            try:
                limit = int(query.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            limit = max(1, min(limit, 200))
            self._json(HTTPStatus.OK, {"entries": self.server.terminal.recent(limit)})
            return
        if route == "/api/files":
            relative = query.get("path", [""])[0]
            try:
                entries = self.server.files.listing(relative)
            except FileNotFoundError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
                return
            except AppError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "detail": str(error)})
                return
            self._json(HTTPStatus.OK, {"path": relative,
                                       "entries": [entry.as_json() for entry in entries]})
            return
        route = PAGES.get(route, route)
        name = Path(route).name
        target = ASSETS / name
        if not target.is_file() or target.parent != ASSETS:
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")
            return
        content_type = CONTENT_TYPES.get(target.suffix, "application/octet-stream")
        self._send(HTTPStatus.OK, target.read_bytes(), content_type)

    def _send_file(self, target, content_type: str, size: int) -> None:
        """Send one file's bytes, read from the file itself and never from a claim."""
        try:
            body = target.read_bytes()
        except OSError:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})
            return
        if len(body) != size:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "changed"})
            return
        self.send_response(HTTPStatus.OK)
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _note(self, source: str, note: dict[str, str] | None) -> None:
        """Post a notice about what just happened, and never fail the request for it."""
        if not note:
            return
        try:
            self.server.notices.post(note["title"], (note.get("body") or "")[:MAX_TEXT],
                                     source=source, level=note.get("level") or "info")
        except NoticeError:
            pass

    def _write_allowed(self) -> bool:
        """A write is same-origin and from this page, or it is not served.

        The interface is bound to loopback, so another process on the device can
        reach it. A write therefore needs the header this page sets and, when the
        browser sends one, an Origin that is this very server: a page on another
        origin cannot send that header without a preflight this server never
        answers.
        """
        if self.headers.get("X-MOMO-Terminal") != "1" and self.headers.get("X-MOMO-Write") != "1":
            return False
        origin = (self.headers.get("Origin") or "").rstrip("/")
        host = self.headers.get("Host") or ""
        if origin and origin != f"http://{host}":
            return False
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return content_type == "application/json"

    def _body(self, limit: int = MAX_BODY) -> dict[str, object]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return {}
        if length <= 0 or length > limit:
            return {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def do_POST(self) -> None:  # noqa: N802 - stdlib signature
        route = urlsplit(self.path).path
        if not self._write_allowed():
            self._json(HTTPStatus.FORBIDDEN, {"error": "not_allowed"})
            return
        body = self._body(MAX_CAPTURE_BODY if route == "/api/camera/capture" else MAX_BODY)
        if route == "/api/notices/post":
            try:
                notice = self.server.notices.post(
                    _text(body.get("title")) or "",
                    _text(body.get("body")) or "",
                    source=_text(body.get("source")) or "system",
                    level=_text(body.get("level")) or "info",
                )
            except NoticeError:
                self._json(HTTPStatus.BAD_REQUEST,
                           {"error": "refused", "reason": "مش قادر أسجل الإشعار"})
                return
            self._json(HTTPStatus.OK, notice.as_json())
            return
        if route == "/api/notices/dismiss":
            notice_id = body.get("id")
            removed = self.server.notices.dismiss(notice_id if isinstance(notice_id, int) else -1)
            self._json(HTTPStatus.OK, {"dismissed": removed,
                                       "count": self.server.notices.unread()})
            return
        if route == "/api/notices/clear":
            removed = self.server.notices.clear()
            self._json(HTTPStatus.OK, {"cleared": removed, "count": 0})
            return
        if route == "/api/calendar/add":
            minutes = body.get("minutes")
            try:
                event = self.server.calendar.add(
                    title=_text(body.get("title")) or "",
                    start=_text(body.get("start")) or "",
                    minutes=minutes if isinstance(minutes, int) else int(str(minutes or "60")),
                    place=_text(body.get("place")) or "",
                )
            except (CalendarError, ValueError) as error:
                reason = str(error) if isinstance(error, CalendarError) else "المدة لازم تكون بالدقايق"
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": reason})
                return
            self._json(HTTPStatus.OK, event.as_json())
            return
        if route == "/api/calendar/remove":
            event_id = body.get("id")
            try:
                removed = self.server.calendar.remove(event_id if isinstance(event_id, int) else -1)
            except CalendarError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"removed": removed})
            return
        if route == "/api/calculator":
            expression = _text(body.get("expression")) or ""
            try:
                result = calculate(expression)
            except CalculatorError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"expression": expression, "result": result})
            return
        if route == "/api/camera/capture":
            try:
                photo = self.server.camera.capture(body.get("data"))
            except CameraError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, photo.as_json())
            return
        if route == "/api/android/enable":
            try:
                state = self.server.android.set_enabled(body.get("enabled") is True)
            except AndroidError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, state.as_json())
            return
        if route == "/api/android/source":
            size = body.get("bytes")
            try:
                state = self.server.android.approve_source(
                    url=_text(body.get("url")) or "",
                    sha256=_text(body.get("sha256")) or "",
                    name=_text(body.get("name")) or "android.img",
                    size=size if isinstance(size, int) else 0,
                )
            except AndroidError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, state.as_json())
            return
        if route == "/api/android/download":
            if body.get("confirm") is not True:
                self._json(HTTPStatus.BAD_REQUEST,
                           {"error": "refused",
                            "reason": "التنزيل محتاج تأكيد صريح على التنزيل نفسه"})
                return
            try:
                state = self.server.android.download(approved=True)
            except AndroidError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, state.as_json())
            return
        if route == "/api/android/forget":
            try:
                state = self.server.android.forget_source()
            except AndroidError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, state.as_json())
            return
        if route == "/api/installer/stage":
            try:
                staged = self.server.installer.stage(body.get("path"))
            except InstallerError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, staged.as_json())
            return
        if route == "/api/notes/save":
            note_id = body.get("id")
            try:
                note = self.server.notes.save(
                    title=_text(body.get("title")) or "",
                    body=_text(body.get("body")) or "",
                    note_id=note_id if isinstance(note_id, int) else None,
                )
            except NotesError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, note.as_json())
            return
        if route == "/api/notes/remove":
            note_id = body.get("id")
            try:
                removed = self.server.notes.remove(note_id if isinstance(note_id, int) else -1)
            except NotesError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"removed": removed})
            return
        if route == "/api/contacts/add":
            try:
                contact = self.server.contacts.add(
                    name=_text(body.get("name")) or "",
                    phone=_text(body.get("phone")) or "",
                    email=_text(body.get("email")) or "",
                    note=_text(body.get("note")) or "",
                )
            except ContactsError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, contact.as_json())
            return
        if route == "/api/contacts/remove":
            contact_id = body.get("id")
            try:
                removed = self.server.contacts.remove(contact_id if isinstance(contact_id, int) else -1)
            except ContactsError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, {"removed": removed})
            return
        if route == "/api/mail/add":
            try:
                port = body.get("port")
                account = self.server.mail.add(
                    address=_text(body.get("address")) or "",
                    host=_text(body.get("host")) or "",
                    port=port if isinstance(port, int) else int(str(port or "993")),
                    username=_text(body.get("username")) or "",
                    password=_text(body.get("password")) or "",
                )
            except (MailError, ValueError):
                self._note(NOTICE_MAIL, notice_for_mail_failure("account"))
                self._json(HTTPStatus.BAD_REQUEST,
                           {"error": "account", "reason": MAIL_REASONS["account"]})
                return
            self._json(HTTPStatus.OK, account.as_json())
            return
        if route == "/api/mail/remove":
            try:
                accounts = self.server.mail.remove(_text(body.get("id")) or "")
            except MailError:
                self._json(HTTPStatus.BAD_REQUEST,
                           {"error": "account", "reason": MAIL_REASONS["account"]})
                return
            self._json(HTTPStatus.OK, {"accounts": [item.as_json() for item in accounts]})
            return
        if route == "/api/mail/fetch":
            try:
                limit = body.get("limit")
                result = self.server.mail.fetch(_text(body.get("id")) or "",
                                                limit if isinstance(limit, int) else 20)
            except MailConnectionError as error:
                self._note(NOTICE_MAIL, notice_for_mail_failure(error.code))
                self._json(HTTPStatus.BAD_REQUEST,
                           {"error": error.code,
                            "reason": MAIL_REASONS.get(error.code, MAIL_REASONS[READ])})
                return
            except MailError:
                self._note(NOTICE_MAIL, notice_for_mail_failure("account"))
                self._json(HTTPStatus.BAD_REQUEST,
                           {"error": "account", "reason": MAIL_REASONS["account"]})
                return
            self._json(HTTPStatus.OK, result)
            return
        if route == "/api/settings/save":
            try:
                stored = self.server.settings.save(
                    provider=_text(body.get("provider")),
                    model=_text(body.get("model")),
                    zone=_text(body.get("zone")),
                    key=_text(body.get("key")),
                )
            except SettingsError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, stored.as_json())
            return
        if route == "/api/settings/clear-key":
            try:
                stored = self.server.settings.clear_key(_text(body.get("provider")))
            except SettingsError as error:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "refused", "reason": str(error)})
                return
            self._json(HTTPStatus.OK, stored.as_json())
            return
        if route == "/api/terminal/exec":
            command = body.get("command")
            if not isinstance(command, str) or not command.strip():
                self._json(HTTPStatus.BAD_REQUEST, {"error": "no_command"})
                return
            result = self.server.terminal.submit(command)
            self._note(NOTICE_TERMINAL, notice_for_terminal(result))
            self._json(HTTPStatus.OK, result)
            return
        if route == "/api/terminal/approve":
            approval_id = body.get("id")
            if not isinstance(approval_id, str) or not approval_id:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "no_id"})
                return
            if body.get("allow") is True:
                result = self.server.terminal.approve(approval_id)
                self._note(NOTICE_TERMINAL, notice_for_terminal(result))
                self._json(HTTPStatus.OK, result)
            else:
                self._json(HTTPStatus.OK, self.server.terminal.deny(approval_id))
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "not_found"})


class UiServer:
    """One interface server, bound to loopback, started and stopped explicitly."""

    def __init__(self, host: str = LOOPBACK, port: int = 0,
                 state: UiState | None = None,
                 files: FilesService | None = None,
                 browser: Browser | None = None,
                 terminal: TerminalService | None = None,
                 settings: SettingsService | None = None,
                 home: HomeService | None = None,
                 mail: MailService | None = None,
                 media: MediaService | None = None,
                 notices: NoticeService | None = None,
                 calendar: CalendarService | None = None,
                 contacts: ContactsService | None = None,
                 camera: CameraService | None = None,
                 notes: NotesService | None = None,
                 installer: InstallerService | None = None,
                 android: AndroidService | None = None) -> None:
        if host != LOOPBACK:
            raise UiUnavailable(
                f"the interface binds {LOOPBACK} only; refusing to serve on {host!r}"
            )
        self.state = state or UiState()
        self.files = files or FilesService()
        self.browser = browser or Browser()
        self.terminal = terminal or TerminalService()
        self.settings = settings or SettingsService()
        self.home = home or HomeService(files=self.files)
        self.mail = mail or MailService()
        self.media = media or MediaService(files=self.files)
        self.notices = notices or NoticeService()
        self.calendar = calendar or CalendarService()
        self.contacts = contacts or ContactsService()
        self.camera = camera or CameraService()
        self.notes = notes or NotesService()
        self.installer = installer or InstallerService(files=self.files)
        self.android = android or AndroidService()
        self._server = ThreadingHTTPServer((host, port), _Handler)
        self._server.state = self.state  # type: ignore[attr-defined]
        self._server.files = self.files  # type: ignore[attr-defined]
        self._server.browser = self.browser  # type: ignore[attr-defined]
        self._server.terminal = self.terminal  # type: ignore[attr-defined]
        self._server.settings = self.settings  # type: ignore[attr-defined]
        self._server.home = self.home  # type: ignore[attr-defined]
        self._server.mail = self.mail  # type: ignore[attr-defined]
        self._server.media = self.media  # type: ignore[attr-defined]
        self._server.notices = self.notices  # type: ignore[attr-defined]
        self._server.calendar = self.calendar  # type: ignore[attr-defined]
        self._server.contacts = self.contacts  # type: ignore[attr-defined]
        self._server.camera = self.camera  # type: ignore[attr-defined]
        self._server.notes = self.notes  # type: ignore[attr-defined]
        self._server.installer = self.installer  # type: ignore[attr-defined]
        self._server.android = self.android  # type: ignore[attr-defined]

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    @property
    def url(self) -> str:
        host, port = self.address
        return f"http://{host}:{port}/"

    def serve_forever(self) -> None:
        self._serving = True
        try:
            self._server.serve_forever()
        finally:
            self._serving = False

    def shutdown(self) -> None:
        # shutdown() waits for a serve_forever() loop, so only call it when one
        # is running; closing the socket is always safe.
        if getattr(self, "_serving", False):
            self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> UiServer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.shutdown()


def build_state(provider: str = "", model: str = "", sandbox: dict[str, object] | None = None,
                runtime: str = "idle", tool_execution: str = "disabled") -> UiState:
    return UiState(runtime=runtime, tool_execution=tool_execution, provider=provider,
                   model=model, sandbox=sandbox or {})


__all__ = ["UiServer", "UiState", "UiUnavailable", "build_state"]
