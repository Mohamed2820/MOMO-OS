# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""A bounded IMAP read: TLS, a timeout, a cap, and headers only.

The client opens a connection only when the person asks for mail, and it reads
headers rather than whole messages: the inbox list needs a sender, a subject and
a date, and a message body is a large thing to pull onto a phone for a list.

Every bound here is deliberate: a timeout on the socket, a maximum number of
messages, a maximum number of bytes read, and a refusal to touch a server that
is not the one stored for the account. The transport is injectable so the
parsing and the bounds are testable without a network.
"""
from __future__ import annotations

import email
import imaplib
import ssl
from dataclasses import dataclass
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

DEFAULT_LIMIT = 20
MAX_LIMIT = 50
MAX_BYTES = 512 * 1024
TIMEOUT_SECONDS = 20.0
HEADER_FIELDS = "(FROM SUBJECT DATE)"


SIGN_IN = "sign_in"
CONNECT = "connect"
READ = "read"

_MESSAGES = {
    SIGN_IN: "the mail server refused the sign-in",
    CONNECT: "the mail server could not be reached",
    READ: "the inbox could not be read",
}


class MailConnectionError(RuntimeError):
    """A failure a person can act on, with no technical detail to leak.

    The reason is a code the interface turns into one fixed sentence. Nothing
    from the socket, the library or the server's own text travels with it.
    """

    def __init__(self, code: str = CONNECT) -> None:
        self.code = code if code in _MESSAGES else CONNECT
        super().__init__(_MESSAGES[self.code])


@dataclass(frozen=True)
class Message:
    """One inbox line: who, what, when."""

    sender: str
    subject: str
    date: str

    def as_json(self) -> dict[str, object]:
        return {"from": self.sender, "subject": self.subject, "date": self.date}


def _text(value: bytes | str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        raw = value
    else:
        raw = value.encode("utf-8", "surrogateescape")
    try:
        return str(make_header(decode_header(raw.decode("utf-8", "replace"))))
    except (UnicodeDecodeError, LookupError):
        return raw.decode("utf-8", "replace")


def _date(value: str) -> str:
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError, IndexError):
        return value


def parse_headers(raw: bytes) -> Message:
    """Turn one fetched header block into a message line."""
    parsed = email.message_from_bytes(raw)
    return Message(sender=_text(parsed.get("From")), subject=_text(parsed.get("Subject")),
                   date=_date(_text(parsed.get("Date"))))


class ImapClient:
    """One connection to one server, with the bounds this module sets."""

    def __init__(self, host: str, port: int = 993, timeout: float = TIMEOUT_SECONDS,
                 factory=None) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self._factory = factory or self._default_factory
        self._client = None

    def _default_factory(self, host: str, port: int, timeout: float):
        context = ssl.create_default_context()
        return imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=timeout)

    def connect(self, username: str, password: str) -> None:
        try:
            self._client = self._factory(self.host, self.port, self.timeout)
        except (TimeoutError, imaplib.IMAP4.error, OSError, ssl.SSLError) as error:
            self._close_quietly()
            raise MailConnectionError(CONNECT) from error
        try:
            self._client.login(username, password)
        except (TimeoutError, imaplib.IMAP4.error, OSError, ssl.SSLError) as error:
            self._close_quietly()
            raise MailConnectionError(SIGN_IN) from error

    def inbox(self, limit: int = DEFAULT_LIMIT) -> list[Message]:
        """The newest messages in the inbox, headers only, within the caps."""
        client = self._client
        if client is None:
            raise MailConnectionError(CONNECT)
        capped = max(1, min(int(limit), MAX_LIMIT))
        try:
            client.select("INBOX", readonly=True)
            status, data = client.search(None, "ALL")
            if status != "OK" or not data or not data[0]:
                return []
            identifiers = data[0].split()
            wanted = identifiers[-capped:]
            messages: list[Message] = []
            total = 0
            for identifier in reversed(wanted):
                status, payload = client.fetch(identifier, f"(BODY.PEEK[HEADER.FIELDS {HEADER_FIELDS}])")
                if status != "OK" or not payload:
                    continue
                for part in payload:
                    if not isinstance(part, tuple) or len(part) < 2:
                        continue
                    block = part[1]
                    if not isinstance(block, bytes):
                        continue
                    total += len(block)
                    if total > MAX_BYTES:
                        return messages
                    messages.append(parse_headers(block))
            return messages
        except (TimeoutError, imaplib.IMAP4.error, OSError, ssl.SSLError) as error:
            raise MailConnectionError(READ) from error

    def close(self) -> None:
        self._close_quietly()

    def _close_quietly(self) -> None:
        client = self._client
        self._client = None
        if client is None:
            return
        try:
            client.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    def __enter__(self) -> ImapClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


__all__ = ["CONNECT", "DEFAULT_LIMIT", "ImapClient", "MAX_BYTES", "MAX_LIMIT",
           "MailConnectionError", "Message", "READ", "SIGN_IN", "TIMEOUT_SECONDS",
           "parse_headers"]
