"""The interface serves on loopback only, with a strict policy, in Arabic RTL."""
from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from intelligence.ui.server import ASSETS, UiServer, UiUnavailable, build_state


class UiServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = build_state(provider="groq", model="openai/gpt-oss-120b",
                                 sandbox={"cgroup_backend": "direct"})
        self.server = UiServer(port=0, state=self.state)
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


if __name__ == "__main__":
    unittest.main()
