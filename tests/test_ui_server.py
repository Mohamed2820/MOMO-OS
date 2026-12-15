"""The interface serves on loopback only, with a strict policy, in Arabic RTL."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from intelligence.mail.service import MailService
from intelligence.mail.store import MailStore
from intelligence.net.fetch import FetchRefused, Page
from intelligence.ui.apps import AppError, FilesService, clock_state
from intelligence.ui.browser import Browser
from intelligence.ui.server import ASSETS, UiServer, UiUnavailable, build_state
from intelligence.ui.settings import SettingsService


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
        self.assertIn('src="/home.js"', markup)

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

class FakeTerminal:
    """A terminal that answers without a shell, for the interface tests."""

    def __init__(self) -> None:
        self.submitted: list[str] = []
        self.answered: list[tuple[str, bool]] = []

    def state(self) -> dict[str, object]:
        return {"workspace": "/tmp/work", "limits": {"memory_bytes": 1, "pids": 2},
                "limits_available": True, "backend": "direct", "backend_detail": "test",
                "session": "idle", "pending": []}

    def submit(self, command: str) -> dict[str, object]:
        self.submitted.append(command)
        if "curl" in command:
            return {"status": "approval", "approval_id": "appr-1", "category": "network",
                    "reason": "curl reaches the network"}
        return {"status": "ran", "output": "hello\n", "exit_code": 0, "truncated": False,
                "timed_out": False, "duration_ms": 3}

    def approve(self, approval_id: str) -> dict[str, object]:
        self.answered.append((approval_id, True))
        return {"status": "ran", "output": "approved\n", "exit_code": 0, "truncated": False,
                "timed_out": False, "duration_ms": 3}

    def deny(self, approval_id: str) -> dict[str, object]:
        self.answered.append((approval_id, False))
        return {"status": "denied", "approval_id": approval_id}

    def recent(self, limit: int = 50) -> list[dict[str, object]]:
        return [{"command": "echo hi", "ran": True, "exit_code": 0}][:limit]


class TerminalUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.terminal = FakeTerminal()
        self.server = UiServer(port=0, terminal=self.terminal)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def post(self, path: str, body: dict[str, object], header: bool = True):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        if header:
            request.add_header("X-MOMO-Terminal", "1")
        return urllib.request.urlopen(request, timeout=10)

    def test_the_terminal_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/terminal", timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الموافقات المستنية", body)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/terminal/exec", {"command": "echo hi"}, header=False)
        self.assertEqual(caught.exception.code, 403)
        self.assertEqual(self.terminal.submitted, [])

    def test_an_allowed_command_runs_through_the_route(self) -> None:
        with self.post("/api/terminal/exec", {"command": "echo hi"}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["status"], "ran")
        self.assertEqual(self.terminal.submitted, ["echo hi"])

    def test_a_command_needing_approval_comes_back_as_a_request(self) -> None:
        with self.post("/api/terminal/exec", {"command": "curl https://example.com"}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["status"], "approval")
        self.assertEqual(payload["approval_id"], "appr-1")

    def test_an_approval_route_runs_the_command(self) -> None:
        with self.post("/api/terminal/approve", {"id": "appr-1", "allow": True}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["status"], "ran")
        self.assertEqual(self.terminal.answered, [("appr-1", True)])

    def test_a_denial_route_runs_nothing(self) -> None:
        with self.post("/api/terminal/approve", {"id": "appr-1", "allow": False}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["status"], "denied")
        self.assertEqual(self.terminal.answered, [("appr-1", False)])

    def test_an_empty_command_is_a_bad_request(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/terminal/exec", {"command": "   "})
        self.assertEqual(caught.exception.code, 400)

    def test_the_state_and_log_routes_answer(self) -> None:
        base = self.server.url.rstrip("/")
        with urllib.request.urlopen(base + "/api/terminal/state", timeout=10) as response:
            state = json.loads(response.read().decode("utf-8"))
        with urllib.request.urlopen(base + "/api/terminal/log?limit=5", timeout=10) as response:
            log = json.loads(response.read().decode("utf-8"))
        self.assertTrue(state["limits_available"])
        self.assertEqual(log["entries"][0]["command"], "echo hi")


class SettingsRouteTests(unittest.TestCase):
    """The settings page saves a key, and no response ever repeats it."""

    KEY = "gsk_route_test_key_0987654321"

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / ".momo"
        self.server = UiServer(port=0, settings=SettingsService(self.root))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def post(self, path: str, body: dict[str, object]):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Write": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def test_the_settings_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/settings", timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الإعدادات", body)

    def test_a_saved_key_never_comes_back_in_a_response(self) -> None:
        with self.post("/api/settings/save",
                       {"provider": "groq", "model": "openai/gpt-oss-120b",
                        "key": self.KEY}) as response:
            saved = response.read().decode("utf-8")
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/settings/state", timeout=10) as response:
            state = response.read().decode("utf-8")
        self.assertNotIn(self.KEY, saved)
        self.assertNotIn(self.KEY, state)
        self.assertIn('"key_present": true', state)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/settings/save",
            data=json.dumps({"provider": "groq", "key": self.KEY}).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)

    def test_an_unknown_provider_is_a_bad_request(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/settings/save", {"provider": "nope", "key": self.KEY})
        self.assertEqual(caught.exception.code, 400)

    def test_the_key_can_be_cleared(self) -> None:
        self.post("/api/settings/save", {"provider": "groq", "key": self.KEY})
        with self.post("/api/settings/clear-key", {"provider": "groq"}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertFalse(payload["key_present"])


class HomeRouteTests(unittest.TestCase):
    """The home screen lists the applications and searches locally."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "report.txt").write_text("x", encoding="utf-8")
        self.server = UiServer(port=0, files=FilesService(self.root))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def test_the_apps_route_lists_every_system_application(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/home/apps", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        hrefs = {app["href"] for app in payload["apps"]}
        self.assertEqual(hrefs, {"/files", "/clock", "/browser", "/terminal", "/settings",
                                 "/calendar", "/contacts", "/camera",
                                 "/calculator", "/notes",
                                 "/music", "/install",
                                 "/android"})

    def test_the_search_route_finds_a_file(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/home/search?q=report", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["results"][0]["name"], "report.txt")

    def test_the_search_route_finds_an_application(self) -> None:
        with urllib.request.urlopen(
                self.server.url.rstrip("/") + "/api/home/search?q=%D8%A7%D9%84%D8%A5%D8%B9%D8%AF%D8%A7%D8%AF%D8%A7%D8%AA",
                timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(any(hit["href"] == "/settings" for hit in payload["results"]))

    def test_an_empty_query_returns_no_results(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/home/search?q=", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["results"], [])

    def test_the_home_page_carries_the_search_and_the_applications(self) -> None:
        with urllib.request.urlopen(self.server.url, timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertIn("ابحث", body)
        self.assertIn("التطبيقات", body)
        self.assertIn('dir="rtl"', body)


class MailRouteTests(unittest.TestCase):
    """The mail page adds an account and never echoes its password."""

    PASSWORD = "made-up-mail-password-1234"

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "mail"
        self.server = UiServer(port=0, mail=MailService(store=MailStore(self.root)))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def post(self, path: str, body: dict[str, object]):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Write": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def test_the_mail_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/mail", timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الصندوق", body)

    def test_an_account_is_added_without_its_password_in_the_answer(self) -> None:
        with self.post("/api/mail/add", {"address": "someone@example.com",
                                         "host": "imap.example.com", "port": 993,
                                         "username": "someone@example.com",
                                         "password": self.PASSWORD}) as response:
            added = response.read().decode("utf-8")
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/mail/accounts", timeout=10) as response:
            listing = response.read().decode("utf-8")
        self.assertNotIn(self.PASSWORD, added)
        self.assertNotIn(self.PASSWORD, listing)
        self.assertIn('"password_present": true', listing)

    def test_a_bad_account_is_a_bad_request(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/mail/add", {"address": "nope", "host": "imap.example.com",
                                        "port": 993, "password": self.PASSWORD})
        self.assertEqual(caught.exception.code, 400)

    def test_a_fetch_for_an_unknown_account_is_a_bad_request(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/mail/fetch", {"id": "acct-9-nobody"})
        self.assertEqual(caught.exception.code, 400)


class MediaRouteTests(unittest.TestCase):
    """The gallery lists media and serves it with a chosen type."""

    PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "photo.png").write_bytes(self.PNG)
        (self.root / "notes.txt").write_text("x", encoding="utf-8")
        self.server = UiServer(port=0, files=FilesService(self.root))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def test_the_media_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/media", timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("المعرض والصوت", body)

    def test_the_listing_route_returns_the_image(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/media/list?kind=image", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual([item["name"] for item in payload["items"]], ["photo.png"])

    def test_a_file_is_served_with_its_type_and_bytes(self) -> None:
        with urllib.request.urlopen(
                self.server.url.rstrip("/") + "/media/file?path=photo.png", timeout=10) as response:
            body = response.read()
            self.assertEqual(response.headers.get("Content-Type"), "image/png")
        self.assertEqual(body, self.PNG)

    def test_a_file_that_is_not_media_is_refused(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(
                self.server.url.rstrip("/") + "/media/file?path=notes.txt", timeout=10)
        self.assertEqual(caught.exception.code, 400)

    def test_an_escape_is_refused(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(
                self.server.url.rstrip("/") + "/media/file?path=../outside.png", timeout=10)
        self.assertEqual(caught.exception.code, 400)

    def test_the_policy_allows_media_from_this_origin(self) -> None:
        with urllib.request.urlopen(self.server.url, timeout=10) as response:
            policy = response.headers.get("Content-Security-Policy", "")
        self.assertIn("media-src 'self'", policy)


class DeviceRouteTests(unittest.TestCase):
    """The settings screen can say true things about the machine."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "one.txt").write_bytes(b"x" * 32)
        self.server = UiServer(port=0, files=FilesService(self.root))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def test_the_device_route_reports_storage(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/device", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["storage"]["files"], 1)
        self.assertEqual(payload["storage"]["used_bytes"], 32)
        self.assertIn("interfaces", payload)
        self.assertIn("battery", payload)

    def test_the_settings_page_carries_the_device_card(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/settings", timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertIn("الجهاز", body)
        self.assertIn("مساحة الملفات", body)


class MailFailureTests(unittest.TestCase):
    """A failure says one fixed sentence, and never the server's own words."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "mail"
        self.store = MailStore(self.root)
        self.server = UiServer(port=0, mail=MailService(store=self.store))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.account = self.store.add(address="someone@example.com", host="imap.example.com",
                                      port=993, username="someone@example.com",
                                      password="made-up-mail-password-1234")

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def post(self, path: str, body: dict[str, object]):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Write": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def test_a_refused_sign_in_says_only_that_the_sign_in_failed(self) -> None:
        class Refusing:
            def login(self, username, password):
                raise OSError("AUTHENTICATIONFAILED: user someone@example.com bad password")

            def select(self, *args, **kwargs):
                return "OK", [b"0"]

            def search(self, *args, **kwargs):
                return "OK", [b""]

            def fetch(self, *args, **kwargs):
                return "OK", []

            def logout(self):
                pass

        from intelligence.mail.imap import ImapClient

        self.server.mail._imap_factory = lambda host, port, **kwargs: ImapClient(
            host, port, factory=lambda h, p, t: Refusing())
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/mail/fetch", {"id": self.account.id})
        self.assertEqual(caught.exception.code, 400)
        body = caught.exception.read().decode("utf-8")
        self.assertIn("فشل الدخول", body)
        self.assertNotIn("AUTHENTICATIONFAILED", body)
        self.assertNotIn("someone@example.com bad password", body)
        self.assertNotIn("OSError", body)

    def test_a_bad_account_says_one_sentence(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/mail/add", {"address": "nope", "host": "imap.example.com",
                                        "port": 993, "password": "made-up-password-1234"})
        body = caught.exception.read().decode("utf-8")
        self.assertIn("مش قادر أتعامل مع الحساب", body)
        self.assertNotIn("email address", body)


class NoticeRouteTests(unittest.TestCase):
    """The notices page lists what happened, and a notice is text."""

    def setUp(self) -> None:
        self.server = UiServer(port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.thread.join(timeout=5)

    def post(self, path: str, body: dict[str, object]):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Write": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def test_the_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/notices", timeout=10) as response:
            body = response.read().decode("utf-8")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الإشعارات", body)

    def test_a_posted_notice_is_listed_and_counted(self) -> None:
        self.post("/api/notices/post", {"title": "خلص الأمر", "source": "terminal"})
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/notices", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["notices"][0]["title"], "خلص الأمر")

    def test_a_notice_can_be_dismissed(self) -> None:
        with self.post("/api/notices/post", {"title": "واحد"}) as response:
            created = json.loads(response.read().decode("utf-8"))
        with self.post("/api/notices/dismiss", {"id": created["id"]}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertTrue(payload["dismissed"])
        self.assertEqual(payload["count"], 0)

    def test_clearing_empties_the_list(self) -> None:
        self.post("/api/notices/post", {"title": "واحد"})
        with self.post("/api/notices/clear", {}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["cleared"], 1)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/notices/post",
            data=json.dumps({"title": "x"}).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
