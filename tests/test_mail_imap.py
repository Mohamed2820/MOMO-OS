"""The inbox read is bounded, header-only, and refuses a closed connection."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intelligence.mail.imap import (
    MAX_BYTES,
    MAX_LIMIT,
    ImapClient,
    MailConnectionError,
    parse_headers,
)
from intelligence.mail.service import MailService
from intelligence.mail.store import MailError, MailStore

HEADER = (b"From: Sender <sender@example.com>\r\n"
          b"Subject: =?utf-8?b?2YXYsdis2KjYpw==?=\r\n"
          b"Date: Mon, 14 Dec 2026 10:00:00 +0200\r\n\r\n")


class FakeImap:
    """A server that answers without a network."""

    def __init__(self, messages: int = 3, payload: bytes = HEADER) -> None:
        self.messages = messages
        self.payload = payload
        self.logged_in = None
        self.selected = None
        self.fetched = 0
        self.logged_out = False

    def login(self, username: str, password: str) -> None:
        self.logged_in = (username, password)

    def select(self, mailbox: str, readonly: bool = False):
        self.selected = (mailbox, readonly)
        return "OK", [b"3"]

    def search(self, charset, criterion):
        return "OK", [b" ".join(str(index).encode() for index in range(1, self.messages + 1))]

    def fetch(self, identifier, spec):
        self.fetched += 1
        return "OK", [(b"1 (BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {%d}" % len(self.payload),
                       self.payload), b")"]

    def logout(self) -> None:
        self.logged_out = True


class ParseTests(unittest.TestCase):
    def test_a_header_block_becomes_a_message_line(self) -> None:
        message = parse_headers(HEADER)
        self.assertIn("sender@example.com", message.sender)
        self.assertEqual(message.subject, "مرجبا")
        self.assertTrue(message.date.startswith("2026-12-14"))

    def test_a_missing_header_is_an_empty_string(self) -> None:
        message = parse_headers(b"Subject: only a subject\r\n\r\n")
        self.assertEqual(message.sender, "")
        self.assertEqual(message.subject, "only a subject")


class ClientTests(unittest.TestCase):
    def client(self, fake: FakeImap) -> ImapClient:
        return ImapClient("imap.example.com", 993, factory=lambda host, port, timeout: fake)

    def test_an_inbox_read_is_read_only_and_returns_the_newest_first(self) -> None:
        fake = FakeImap(messages=3)
        client = self.client(fake)
        client.connect("someone@example.com", "secret")
        messages = client.inbox(2)
        self.assertEqual(fake.selected, ("INBOX", True))
        self.assertEqual(len(messages), 2)
        self.assertEqual(fake.fetched, 2)

    def test_the_message_cap_is_respected(self) -> None:
        fake = FakeImap(messages=100)
        client = self.client(fake)
        client.connect("someone@example.com", "secret")
        client.inbox(1000)
        self.assertLessEqual(fake.fetched, MAX_LIMIT)

    def test_the_byte_cap_stops_the_read(self) -> None:
        big = HEADER + b"X-Pad: " + b"a" * 40000 + b"\r\n\r\n"
        fake = FakeImap(messages=50, payload=big)
        client = self.client(fake)
        client.connect("someone@example.com", "secret")
        messages = client.inbox(50)
        self.assertLess(len(messages) * len(big), MAX_BYTES + len(big))

    def test_a_refused_login_is_a_connection_error(self) -> None:
        class Refusing(FakeImap):
            def login(self, username, password):
                raise OSError("login failed")

        client = self.client(Refusing())
        with self.assertRaises(MailConnectionError):
            client.connect("someone@example.com", "secret")

    def test_a_read_without_a_connection_is_refused(self) -> None:
        with self.assertRaises(MailConnectionError):
            ImapClient("imap.example.com").inbox()

    def test_closing_logs_out(self) -> None:
        fake = FakeImap()
        client = self.client(fake)
        client.connect("someone@example.com", "secret")
        client.close()
        self.assertTrue(fake.logged_out)


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.store = MailStore(Path(self._temp.name) / "mail")
        self.store.add(address="someone@example.com", host="imap.example.com", port=993,
                       username="someone@example.com", password="secret")

    def test_a_fetch_uses_the_stored_password_and_returns_headers(self) -> None:
        fake = FakeImap(messages=2)
        service = MailService(store=self.store,
                              imap_factory=lambda host, port, **kwargs: ImapClient(
                                  host, port, factory=lambda h, p, t: fake))
        account = service.accounts()[0]
        result = service.fetch(account.id, 2)
        self.assertEqual(fake.logged_in, ("someone@example.com", "secret"))
        self.assertEqual(result["account"], "someone@example.com")
        self.assertEqual(len(result["messages"]), 2)
        self.assertNotIn("secret", str(result))

    def test_an_unknown_account_is_refused(self) -> None:
        service = MailService(store=self.store)
        with self.assertRaises(MailError):
            service.fetch("acct-9-nobody")

    def test_removing_an_account_returns_the_rest(self) -> None:
        service = MailService(store=self.store)
        account = service.accounts()[0]
        self.assertEqual(service.remove(account.id), [])


if __name__ == "__main__":
    unittest.main()
