"""Every page the interface serves loads, in Arabic, right to left, with no inline code.

A new application adds a page and forgets to link it, or adds a route and forgets the
page, and nothing fails until someone opens it. This test opens them all in one
server and checks the things that are true of every page, so a new one cannot quietly
break the house rules.
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from intelligence.compat.probe import Facts
from intelligence.ui.android import AndroidService
from intelligence.ui.apps import FilesService
from intelligence.ui.server import PAGES, UiServer

# Every GET route the interface answers, and the status it answers with on a fresh
# device: a page or a list, never a 500.
READ_ROUTES = ("/api/status", "/api/clock", "/api/history", "/api/notices", "/api/device",
               "/api/media/list?kind=image", "/api/media/list?kind=audio", "/api/calendar",
               "/api/contacts", "/api/notes", "/api/camera", "/api/installer", "/api/android",
               "/api/home/apps", "/api/home/search?q=" + urllib.parse.quote("ملف"), "/api/settings/state",
               "/api/terminal/state", "/api/terminal/log", "/api/mail/accounts", "/api/files")


class EveryPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.server = UiServer(port=0, files=FilesService(self.root / "files"),
                               android=AndroidService(root=self.root / "android", facts=Facts()))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def get(self, path: str):
        return urllib.request.urlopen(self.server.url.rstrip("/") + path, timeout=15)

    def test_every_page_loads_in_arabic_and_right_to_left(self) -> None:
        for route in sorted(PAGES):
            with self.subTest(route=route), self.get(route) as response:
                body = response.read().decode("utf-8")
                self.assertEqual(response.status, 200)
                self.assertIn('dir="rtl"', body)
                self.assertIn('lang="ar"', body)
                self.assertIn('name="viewport"', body)

    def test_no_page_carries_inline_script_or_style(self) -> None:
        for route in sorted(PAGES):
            with self.subTest(route=route), self.get(route) as response:
                body = response.read().decode("utf-8")
                self.assertNotIn("<script>", body)
                self.assertNotIn("<style>", body)
                self.assertNotIn(" onclick=", body)

    def test_every_page_links_back_to_the_home_screen(self) -> None:
        for route in sorted(PAGES):
            if route == "/":
                continue
            with self.subTest(route=route), self.get(route) as response:
                body = response.read().decode("utf-8")
                self.assertIn('href="/"', body)

    def test_every_page_carries_the_security_policy(self) -> None:
        for route in sorted(PAGES):
            with self.subTest(route=route), self.get(route) as response:
                policy = response.headers.get("Content-Security-Policy", "")
                self.assertIn("default-src 'none'", policy)
                self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(response.headers.get("Cache-Control"), "no-store")

    def test_every_read_route_answers_and_never_500s(self) -> None:
        for route in READ_ROUTES:
            with self.subTest(route=route):
                try:
                    with self.get(route) as response:
                        status = response.status
                        body = response.read().decode("utf-8")
                except urllib.error.HTTPError as error:
                    status = error.code
                    body = error.read().decode("utf-8")
                self.assertIn(status, (200, 400), f"{route} answered {status}")
                self.assertIsInstance(json.loads(body), dict)

    def test_every_application_on_the_home_screen_has_a_page(self) -> None:
        with self.get("/api/home/apps") as response:
            apps = json.loads(response.read().decode("utf-8"))["apps"]
        self.assertGreaterEqual(len(apps), 12)
        for app in apps:
            with self.subTest(app=app["id"]):
                self.assertIn(app["href"], PAGES)


if __name__ == "__main__":
    unittest.main()
