"""The Android page reports the truth: off, what is missing, and no image."""
from __future__ import annotations

import hashlib
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from intelligence.compat.image import MIN_IMAGE_BYTES
from intelligence.compat.probe import Facts
from intelligence.ui.android import AndroidError, AndroidService
from intelligence.ui.apps import FilesService
from intelligence.ui.server import ASSETS, UiServer

READY = Facts(filesystems="nodev\tbinderfs\n", misc="1 binder\n2 ashmem\n",
              cgroup_entries=("cgroup.controllers",), loop_control=True,
              lxc="/usr/bin/lxc-start", wayland="wayland-0")
DIGEST = "a" * 64


class AndroidServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def test_the_layer_is_off_and_says_why_it_cannot_start(self) -> None:
        state = AndroidService(root=self.root, facts=Facts()).state()
        payload = state.as_json()
        self.assertFalse(payload["enabled"])
        self.assertFalse(payload["can_start"])
        self.assertIn("off", payload["reasons"])
        self.assertIn("binderfs", payload["reasons"])
        self.assertIn("مقفول", payload["start_problem"])

    def test_turning_it_on_is_refused_when_the_kernel_is_missing_a_piece(self) -> None:
        service = AndroidService(root=self.root, facts=Facts())
        with self.assertRaises(AndroidError) as caught:
            service.set_enabled(True)
        self.assertIn("binderfs", str(caught.exception))
        self.assertFalse(service.state().enabled)

    def test_turning_it_on_works_on_a_host_that_can_carry_it(self) -> None:
        service = AndroidService(root=self.root, facts=READY)
        self.assertTrue(service.set_enabled(True).enabled)
        self.assertTrue(service.state().enabled)
        self.assertFalse(service.set_enabled(False).enabled)

    def test_an_enabled_layer_with_no_image_still_says_no_image(self) -> None:
        service = AndroidService(root=self.root, facts=READY)
        service.set_enabled(True)
        payload = service.state().as_json()
        self.assertIn("no_source", payload["reasons"])
        self.assertIn("مفيش صورة", payload["start_problem"])

    def test_a_source_is_recorded_only_when_it_is_https_with_a_digest(self) -> None:
        service = AndroidService(root=self.root, facts=READY)
        for url, digest in (("http://example.com/a.img", DIGEST), ("https://x/a.img", "abc")):
            with self.subTest(url=url), self.assertRaises(AndroidError):
                service.approve_source(url, digest)
        state = service.approve_source("https://example.com/a.img", DIGEST.upper())
        self.assertEqual(state.source.sha256, DIGEST)

    def test_the_recorded_source_is_private_and_can_be_forgotten(self) -> None:
        service = AndroidService(root=self.root, facts=READY)
        service.approve_source("https://example.com/a.img", DIGEST)
        path = self.root / "android.json"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIsNone(service.forget_source().source)
        self.assertFalse(path.read_text(encoding="utf-8").find("example.com") >= 0)

    def test_a_download_needs_a_yes_of_its_own(self) -> None:
        service = AndroidService(root=self.root, facts=READY)
        service.set_enabled(True)
        service.approve_source("https://example.com/a.img", DIGEST)
        with self.assertRaises(AndroidError) as caught:
            service.download()
        self.assertIn("موافقة", str(caught.exception))
        self.assertFalse((self.root / "images").exists())

    def test_a_download_is_refused_while_the_layer_is_off(self) -> None:
        service = AndroidService(root=self.root, facts=READY)
        service.approve_source("https://example.com/a.img", DIGEST)
        with self.assertRaises(AndroidError) as caught:
            service.download(approved=True)
        self.assertIn("مقفول", str(caught.exception))

    def test_a_download_is_refused_when_the_kernel_cannot_carry_it(self) -> None:
        # Written straight into the state: a host that cannot carry the layer cannot
        # be talked into "enabled", and this test is about the gate after that one.
        (self.root / "android.json").write_text(json.dumps({
            "enabled": True,
            "source": {"url": "https://example.com/a.img", "sha256": DIGEST,
                       "bytes": 0, "name": "android.img"}}), encoding="utf-8")
        service = AndroidService(root=self.root, facts=Facts())
        with self.assertRaises(AndroidError) as caught:
            service.download(approved=True)
        self.assertIn("binderfs", str(caught.exception))

    def test_a_download_with_every_gate_passes_and_records_the_image(self) -> None:
        payload = b"i" * MIN_IMAGE_BYTES
        service = AndroidService(root=self.root, facts=READY)
        service.set_enabled(True)
        service.approve_source("https://example.com/a.img",
                               hashlib.sha256(payload).hexdigest(), "android.img", len(payload))
        state = service.download(approved=True, opener=lambda url: io.BytesIO(payload))
        self.assertEqual(state.image, str(self.root / "images" / "android.img"))
        self.assertEqual((self.root / "images" / "android.img").stat().st_mode & 0o777, 0o600)

    def test_a_download_that_does_not_match_its_hash_records_nothing(self) -> None:
        payload = b"i" * MIN_IMAGE_BYTES
        service = AndroidService(root=self.root, facts=READY)
        service.set_enabled(True)
        service.approve_source("https://example.com/a.img", "0" * 64, "android.img", len(payload))
        with self.assertRaises(AndroidError):
            service.download(approved=True, opener=lambda url: io.BytesIO(payload))
        self.assertIsNone(service.state().image)

    def test_recording_a_source_is_not_a_download(self) -> None:
        service = AndroidService(root=self.root, facts=READY)
        service.approve_source("https://example.com/a.img", DIGEST)
        self.assertFalse((self.root / "images").exists())
        self.assertIsNone(service.state().image)

    def test_this_module_never_opens_a_socket_itself(self) -> None:
        source = Path(__import__("intelligence.ui.android", fromlist=["x"]).__file__).read_text(
            encoding="utf-8")
        for forbidden in ("urlopen", "subprocess", "socket"):
            self.assertNotIn(forbidden, source)

    def test_the_page_says_nothing_has_run(self) -> None:
        markup = (ASSETS / "android.html").read_text(encoding="utf-8")
        self.assertIn("مفيش حاوية اشتغلت", markup)
        self.assertIn("مفيش صورة اتنزّلت", markup)

    def test_the_page_asks_a_second_time_before_downloading(self) -> None:
        markup = (ASSETS / "android.html").read_text(encoding="utf-8")
        script = (ASSETS / "android.js").read_text(encoding="utf-8")
        self.assertIn("متأكد", markup)
        self.assertIn("confirm: true", script)
        self.assertNotIn('"/api/android/download", {}', script)


class AndroidRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        self.server = UiServer(port=0, files=FilesService(root / "files"),
                               android=AndroidService(root=root / "state", facts=Facts()))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def get(self, path: str):
        return urllib.request.urlopen(self.server.url.rstrip("/") + path, timeout=10)

    def post(self, path: str, body: dict[str, object]):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Write": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def test_the_page_is_arabic_and_right_to_left(self) -> None:
        with self.get("/android") as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("أندرويد", body)

    def test_the_state_route_reports_off_and_the_missing_pieces(self) -> None:
        with self.get("/api/android") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertFalse(payload["enabled"])
        self.assertIn("binderfs", payload["reasons"])

    def test_enabling_on_a_host_that_cannot_carry_it_is_refused(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/android/enable", {"enabled": True})
        self.assertEqual(caught.exception.code, 400)

    def test_a_bad_source_is_refused_and_a_good_one_is_recorded(self) -> None:
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/android/source", {"url": "http://x/a.img", "sha256": DIGEST})
        with self.post("/api/android/source", {"url": "https://example.com/a.img",
                                              "sha256": DIGEST}) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["source"]["url"], "https://example.com/a.img")
        with self.post("/api/android/forget", {}) as response:
            self.assertIsNone(json.loads(response.read().decode("utf-8"))["source"])

    def test_a_download_without_an_explicit_confirm_is_refused(self) -> None:
        for body in ({}, {"confirm": False}, {"confirm": "yes"}):
            with self.subTest(body=body), self.assertRaises(urllib.error.HTTPError) as caught:
                self.post("/api/android/download", body)
            self.assertEqual(caught.exception.code, 400)

    def test_a_confirmed_download_is_refused_when_the_kernel_cannot_carry_it(self) -> None:
        with self.post("/api/android/source", {"url": "https://example.com/a.img",
                                              "sha256": DIGEST}) as response:
            self.assertEqual(response.status, 200)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/android/download", {"confirm": True})
        self.assertEqual(caught.exception.code, 400)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/android/enable",
            data=json.dumps({"enabled": True}).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
