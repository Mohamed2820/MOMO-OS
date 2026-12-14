"""The interface serves on loopback only, with a strict policy, in Arabic RTL."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from intelligence.net.fetch import FetchRefused, Page
from intelligence.ui.apps import AppError, FilesService, clock_state
from intelligence.ui.browser import Browser
from intelligence.ui.server import ASSETS, UiServer, UiUnavailable, build_state


class UiServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.state = build_state(provider="groq", model="openai/gpt-oss-120b",
                                 sandbox={"cgroup_backend": "direct"})
        self.root = Path(self._temp.name)
        (self.root / "notes.txt").write_text("hello", encoding="utf-8")
        (self.root / "sub").mkdir()
        self.server = UiServer(port=0, state=self.state, files=FilesService(self.root))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def get(self, path: str):
        return urllib.request.urlopen(self.server.url.rstrip("/") + path, timeout=10)

    def test_the_interface_binds_loopback_only(self) -> None:
        host, port = self.server.address
        self.assertEqual(host, "127.0.0.1")
        self.assertGreater(port, 0)

    def test_a_public_bind_is_refused(self) -> None:
        with self.assertRaises(UiUnavailable) as caught:
            UiServer(host="0.0.0.0", port=0)
        self.assertIn("127.0.0.1 only", str(caught.exception))

    def test_the_page_is_arabic_and_right_to_left(self) -> None:
        with self.get("/") as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn('lang="ar"', body)
            self.assertIn("حالة النظام", body)

    def test_every_response_carries_the_security_policy(self) -> None:
        for path in ("/", "/app.css", "/api/status"):
            with self.subTest(path=path), self.get(path) as response:
                policy = response.headers.get("Content-Security-Policy", "")
                self.assertIn("default-src 'none'", policy)
                self.assertIn("script-src 'self'", policy)
                self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(response.headers.get("Cache-Control"), "no-store")

    def test_the_page_has_no_inline_script_or_style(self) -> None:
        markup = (ASSETS / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", markup)
        self.assertNotIn("style=", markup)
        self.assertIn('src="/app.js"', markup)

    def test_the_status_api_reports_the_runtime_honestly(self) -> None:
        with self.get("/api/status") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["tool_execution"], "disabled")
        self.assertEqual(payload["provider"], "groq")
        self.assertEqual(payload["sandbox"]["cgroup_backend"], "direct")

    def test_an_unknown_path_is_a_plain_not_found(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/nope")
        self.assertEqual(caught.exception.code, 404)

    def test_a_path_traversal_attempt_reaches_no_file(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/../server.py")
        self.assertEqual(caught.exception.code, 404)

    def test_the_assets_directory_is_inside_the_package(self) -> None:
        self.assertEqual(Path(ASSETS).name, "assets")
        self.assertTrue((ASSETS / "index.html").is_file())
        self.assertTrue((ASSETS / "app.js").is_file())


class OldWebViewCompatibilityTests(unittest.TestCase):
    """The shipped assets must render on the WebView an old Android device has."""

    def test_the_stylesheet_uses_no_custom_properties_or_grid(self) -> None:
        css = (ASSETS / "app.css").read_text(encoding="utf-8")
        self.assertNotIn("var(--", css)
        self.assertNotIn(":root", css)
        self.assertNotIn("display: grid", css)
        self.assertNotIn("grid-template", css)
        self.assertNotIn("dir=", css)

    def test_the_script_uses_no_fetch_or_modern_syntax(self) -> None:
        script = (ASSETS / "app.js").read_text(encoding="utf-8")
        for banned in ("fetch(", "=>", "async ", "await ", "const ", "let ", "`"):
            self.assertNotIn(banned, script, f"{banned!r} is not available on an old WebView")
        self.assertIn("XMLHttpRequest", script)

    def test_the_markup_is_a_plain_document(self) -> None:
        markup = (ASSETS / "index.html").read_text(encoding="utf-8")
        self.assertTrue(markup.lstrip().lower().startswith("<!doctype html>"))
        self.assertNotIn("type=\"module\"", markup)


class FileServiceTests(unittest.TestCase):
    """The file application lists one box and cannot leave it."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "keep.txt").write_text("hello", encoding="utf-8")
        (self.root / "folder").mkdir()
        (self.root / "folder" / "inner.txt").write_text("x", encoding="utf-8")
        self.service = FilesService(self.root)

    def test_it_lists_files_and_directories(self) -> None:
        names = {entry.name: entry.kind for entry in self.service.listing()}
        self.assertEqual(names["keep.txt"], "file")
        self.assertEqual(names["folder"], "dir")

    def test_it_descends_into_a_subdirectory(self) -> None:
        entries = self.service.listing("folder")
        self.assertEqual([entry.name for entry in entries], ["inner.txt"])

    def test_a_parent_path_is_refused(self) -> None:
        for attempt in ("..", "../..", "folder/../../etc"):
            with self.subTest(attempt=attempt):
                with self.assertRaises(AppError):
                    self.service.listing(attempt)

    def test_an_absolute_path_is_refused(self) -> None:
        with self.assertRaises(AppError):
            self.service.listing("/etc")

    def test_a_symlink_out_of_the_box_is_shown_but_not_followed(self) -> None:
        link = self.root / "escape"
        try:
            link.symlink_to("/etc")
        except OSError:
            self.skipTest("this host cannot create a symlink")
        kinds = {entry.name: entry.kind for entry in self.service.listing()}
        self.assertEqual(kinds["escape"], "link")

    def test_a_missing_directory_is_not_found(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.service.listing("nope")


class ClockTests(unittest.TestCase):
    def test_the_host_time_is_reported_in_utc(self) -> None:
        state = clock_state(now=0, zone="Africa/Cairo")
        self.assertEqual(state["epoch"], 0)
        self.assertEqual(state["zone"], "Africa/Cairo")
        self.assertEqual(state["offset_seconds"], 7200)
        self.assertTrue(state["local"].startswith("1970-01-01T02:00:00"))

    def test_an_unknown_zone_falls_back_to_utc(self) -> None:
        state = clock_state(now=0, zone="Mars/Olympus")
        self.assertEqual(state["zone"], "UTC")
        self.assertEqual(state["offset_seconds"], 0)


class ApplicationRouteTests(unittest.TestCase):
    """The applications answer over HTTP, and the pages are RTL."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        (root / "doc.txt").write_text("abc", encoding="utf-8")
        self.server = UiServer(port=0, files=FilesService(root))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def get(self, path: str):
        return urllib.request.urlopen(self.server.url.rstrip("/") + path, timeout=10)

    def test_the_files_page_is_rtl_and_names_the_application(self) -> None:
        with self.get("/files") as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الملفات", body)

    def test_the_clock_page_is_rtl_and_names_the_application(self) -> None:
        with self.get("/clock") as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الوقت والتاريخ", body)

    def test_the_files_api_returns_the_listing(self) -> None:
        with self.get("/api/files") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual([entry["name"] for entry in payload["entries"]], ["doc.txt"])

    def test_the_files_api_refuses_an_escape(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/files?path=..%2F..%2Fetc")
        self.assertEqual(caught.exception.code, 400)

    def test_the_clock_api_answers_with_a_zone(self) -> None:
        with self.get("/api/clock?zone=Africa/Cairo") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["zone"], "Africa/Cairo")
        self.assertIn("utc", payload)


class BrowserTests(unittest.TestCase):
    """The browser navigates when asked, records locally, and refuses the rest."""

    def test_a_navigation_is_recorded(self) -> None:
        page = Page(url="https://example.com/", title="Example", text="hello",
                    content_type="text/html", truncated=False)
        browser = Browser(fetcher=lambda url: page)
        browser.navigate("https://example.com/")
        self.assertEqual(len(browser.history), 1)
        self.assertTrue(browser.history[0].ok)
        self.assertEqual(browser.history[0].title, "Example")

    def test_a_refusal_is_recorded_and_raised(self) -> None:
        def refuse(url):
            raise FetchRefused("the host resolves to a private or local address: 127.0.0.1")

        browser = Browser(fetcher=refuse)
        with self.assertRaises(FetchRefused):
            browser.navigate("http://127.0.0.1/")
        self.assertEqual(len(browser.history), 1)
        self.assertFalse(browser.history[0].ok)

    def test_history_is_bounded(self) -> None:
        page = Page(url="https://example.com/", title="t", text="x",
                    content_type="text/html", truncated=False)
        browser = Browser(max_history=3, fetcher=lambda url: page)
        for _ in range(10):
            browser.navigate("https://example.com/")
        self.assertEqual(len(browser.history), 3)


class BrowserRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        page = Page(url="https://example.com/", title="Example", text="مرحبا",
                    content_type="text/html", truncated=False)

        def fetcher(url):
            if "private" in url:
                raise FetchRefused("the host resolves to a private or local address")
            return page

        self.server = UiServer(port=0, browser=Browser(fetcher=fetcher))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def get(self, path: str):
        return urllib.request.urlopen(self.server.url.rstrip("/") + path, timeout=10)

    def test_the_browser_page_is_rtl(self) -> None:
        with self.get("/browser") as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("المتصفح", body)

    def test_a_navigation_returns_the_page_text(self) -> None:
        with self.get("/api/browse?url=https%3A%2F%2Fexample.com%2F") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["title"], "Example")
        self.assertEqual(payload["text"], "مرحبا")

    def test_a_private_address_is_refused_with_400(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/browse?url=http%3A%2F%2Fprivate.example%2F")
        self.assertEqual(caught.exception.code, 400)

    def test_an_empty_address_is_refused_with_400(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.get("/api/browse")
        self.assertEqual(caught.exception.code, 400)

    def test_the_history_route_lists_the_visit(self) -> None:
        self.get("/api/browse?url=https%3A%2F%2Fexample.com%2F")
        with self.get("/api/history") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["history"][0]["url"], "https://example.com/")


if __name__ == "__main__":
    unittest.main()
