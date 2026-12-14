"""Real events become notices: a command that failed, mail that did not load."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from intelligence.mail.imap import CONNECT, SIGN_IN, MailConnectionError
from intelligence.mail.store import MailError
from intelligence.ui.apps import FilesService
from intelligence.ui.notices import NoticeService
from intelligence.ui.server import UiServer


class StubTerminal:
    """A terminal that answers with the outcome a test needs, and runs nothing."""

    def __init__(self, result: dict[str, object]) -> None:
        self.result = result
        self.submitted: list[str] = []

    def submit(self, command: str) -> dict[str, object]:
        self.submitted.append(command)
        return dict(self.result)

    def approve(self, approval_id: str) -> dict[str, object]:
        return dict(self.result)

    def deny(self, approval_id: str) -> dict[str, object]:
        return {"status": "denied"}


class StubMail:
    """A mail service whose every call fails the way a test asks."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def fetch(self, account_id: str, limit: int = 20) -> dict[str, object]:
        if self.error is None:
            return {"messages": []}
        raise self.error

    def add(self, **fields: object) -> object:
        if self.error is None:
            raise AssertionError("this test expected a failure")
        raise self.error


class NoticeEventTests(unittest.TestCase):
    def build(self, terminal: StubTerminal, mail: StubMail) -> UiServer:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        self.notices = NoticeService()
        server = UiServer(port=0, files=FilesService(root), terminal=terminal,  # type: ignore[arg-type]
                          mail=mail, notices=self.notices)  # type: ignore[arg-type]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        return server

    def post(self, server: UiServer, path: str, body: dict[str, object]):
        request = urllib.request.Request(
            server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Terminal": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def posted(self) -> list[dict[str, object]]:
        return [notice.as_json() for notice in self.notices.listing()]

    def test_a_command_that_exits_nonzero_posts_a_warning(self) -> None:
        terminal = StubTerminal({"status": "ran", "exit_code": 3, "timed_out": False,
                                 "text": "", "truncated": False, "duration_ms": 5})
        server = self.build(terminal, StubMail())
        with self.post(server, "/api/terminal/exec", {"command": "ls /nowhere"}) as response:
            self.assertEqual(response.status, 200)
        notices = self.posted()
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["level"], "warn")
        self.assertEqual(notices[0]["source"], "terminal")
        self.assertIn("3", str(notices[0]["body"]))

    def test_a_command_that_succeeds_posts_nothing(self) -> None:
        terminal = StubTerminal({"status": "ran", "exit_code": 0, "timed_out": False,
                                 "text": "hi", "truncated": False, "duration_ms": 3})
        server = self.build(terminal, StubMail())
        with self.post(server, "/api/terminal/exec", {"command": "echo hi"}) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.posted(), [])

    def test_a_command_that_timed_out_posts_a_warning(self) -> None:
        terminal = StubTerminal({"status": "ran", "exit_code": None, "timed_out": True,
                                 "text": "", "truncated": False, "duration_ms": 30000})
        server = self.build(terminal, StubMail())
        with self.post(server, "/api/terminal/exec", {"command": "sleep 999"}) as response:
            self.assertEqual(response.status, 200)
        notices = self.posted()
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["level"], "warn")
        self.assertIn("وقت", str(notices[0]["body"]))

    def test_a_terminal_that_cannot_run_posts_an_error(self) -> None:
        terminal = StubTerminal({"status": "unavailable",
                                 "reason": "the terminal will not run without kernel isolation"})
        server = self.build(terminal, StubMail())
        with self.post(server, "/api/terminal/exec", {"command": "echo hi"}) as response:
            self.assertEqual(response.status, 200)
        notices = self.posted()
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["level"], "error")

    def test_a_refused_command_posts_nothing(self) -> None:
        terminal = StubTerminal({"status": "refused", "category": "destructive",
                                 "reason": "that command deletes"})
        server = self.build(terminal, StubMail())
        with self.post(server, "/api/terminal/exec", {"command": "rm -rf /"}) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.posted(), [])

    def test_mail_that_fails_to_load_posts_the_same_sentence_the_page_shows(self) -> None:
        server = self.build(StubTerminal({"status": "ran", "exit_code": 0}),
                            StubMail(MailConnectionError(SIGN_IN)))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(server, "/api/mail/fetch", {"id": "a1"})
        self.assertEqual(caught.exception.code, 400)
        notices = self.posted()
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["source"], "mail")
        self.assertEqual(notices[0]["body"], "فشل الدخول")
        self.assertNotIn("imap", str(notices[0]).lower())

    def test_a_connection_failure_posts_its_own_sentence(self) -> None:
        server = self.build(StubTerminal({"status": "ran", "exit_code": 0}),
                            StubMail(MailConnectionError(CONNECT)))
        with self.assertRaises(urllib.error.HTTPError):
            self.post(server, "/api/mail/fetch", {"id": "a1"})
        self.assertEqual([notice["body"] for notice in self.posted()], ["مش قادر أوصل للسيرفر"])

    def test_adding_an_account_that_fails_never_puts_the_password_in_a_notice(self) -> None:
        server = self.build(StubTerminal({"status": "ran", "exit_code": 0}), StubMail(MailError("no")))
        with self.assertRaises(urllib.error.HTTPError):
            self.post(server, "/api/mail/add", {"address": "a@example.com", "host": "imap.example.com",
                                                "port": 993, "username": "a@example.com",
                                                "password": "made-up-secret-value"})
        notices = self.posted()
        self.assertEqual(len(notices), 1)
        self.assertNotIn("made-up-secret-value", json.dumps(notices, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
