"""The camera stores a real still, and refuses everything that is not one."""
from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from intelligence.ui.apps import FilesService
from intelligence.ui.camera import MAX_CAPTURE_BYTES, PREFIX, CameraError, CameraService
from intelligence.ui.media import MediaService
from intelligence.ui.server import UiServer

JPEG = base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 64).decode()
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()


class CameraServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.service = CameraService(root=self.root)

    def test_a_jpeg_is_stored_under_a_name_this_device_made(self) -> None:
        photo = self.service.capture("data:image/jpeg;base64," + JPEG)
        self.assertTrue(photo.name.startswith(PREFIX))
        self.assertTrue(photo.name.endswith(".jpg"))
        self.assertTrue((self.root / photo.name).is_file())
        self.assertEqual([item.name for item in self.service.listing()], [photo.name])

    def test_a_png_is_accepted_too(self) -> None:
        photo = self.service.capture("data:image/png;base64," + PNG)
        self.assertTrue(photo.name.endswith(".png"))

    def test_a_name_from_the_caller_is_never_used(self) -> None:
        photo = self.service.capture("data:image/jpeg;base64," + JPEG)
        self.assertNotIn("/", photo.name)
        self.assertNotIn("..", photo.name)

    def test_a_payload_that_is_not_a_data_url_is_refused(self) -> None:
        for bad in (None, 7, "", "hello", "data:text/plain;base64," + JPEG):
            with self.subTest(bad=bad), self.assertRaises(CameraError):
                self.service.capture(bad)

    def test_a_format_this_device_does_not_write_is_refused(self) -> None:
        with self.assertRaises(CameraError):
            self.service.capture("data:image/gif;base64," + JPEG)

    def test_bytes_that_are_not_the_format_they_claim_are_refused(self) -> None:
        liar = base64.b64encode(b"this is not a picture at all").decode()
        with self.assertRaises(CameraError):
            self.service.capture("data:image/jpeg;base64," + liar)

    def test_a_payload_that_is_not_base64_is_refused(self) -> None:
        with self.assertRaises(CameraError):
            self.service.capture("data:image/jpeg;base64,!!!!not base64!!!!")

    def test_a_still_over_the_cap_is_refused(self) -> None:
        big = base64.b64encode(b"\xff\xd8\xff" + b"0" * (MAX_CAPTURE_BYTES + 10)).decode()
        with self.assertRaises(CameraError):
            self.service.capture("data:image/jpeg;base64," + big)
        self.assertEqual(self.service.listing(), [])

    def test_the_still_is_private(self) -> None:
        photo = self.service.capture("data:image/jpeg;base64," + JPEG)
        self.assertEqual((self.root / photo.name).stat().st_mode & 0o777, 0o600)

    def test_the_folder_is_bounded(self) -> None:
        service = CameraService(root=self.root, max_captures=2)
        service.capture("data:image/jpeg;base64," + JPEG)
        service.capture("data:image/jpeg;base64," + JPEG)
        with self.assertRaises(CameraError):
            service.capture("data:image/jpeg;base64," + JPEG)

    def test_the_gallery_already_sees_what_the_camera_wrote(self) -> None:
        photo = self.service.capture("data:image/jpeg;base64," + JPEG)
        seen = MediaService(files=FilesService(self.root)).listing("image")
        self.assertIn(photo.name, [item.name for item in seen])


class CameraRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        self.server = UiServer(port=0, files=FilesService(root),
                               camera=CameraService(root=root))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def post(self, path: str, body: dict[str, object], header: str = "X-MOMO-Write"):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", header: "1"},
        )
        return urllib.request.urlopen(request, timeout=20)

    def test_the_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/camera", timeout=10) as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("الكاميرا", body)

    def test_a_capture_goes_through_the_route_and_is_listed(self) -> None:
        with self.post("/api/camera/capture", {"data": "data:image/jpeg;base64," + JPEG}) as response:
            photo = json.loads(response.read().decode("utf-8"))
        self.assertTrue(photo["name"].startswith(PREFIX))
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/camera", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["count"], 1)

    def test_a_payload_that_is_not_an_image_is_refused_with_a_reason(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/camera/capture", {"data": "hello"})
        self.assertEqual(caught.exception.code, 400)

    def test_a_capture_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/camera/capture",
            data=json.dumps({"data": "data:image/jpeg;base64," + JPEG}).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
