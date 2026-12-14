"""The installer stages a real package, refuses a fake one, and installs nothing."""
from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from intelligence.ui.apps import FilesService
from intelligence.ui.installer import InstallerError, InstallerService
from intelligence.ui.server import ASSETS, UiServer


def apk_bytes() -> bytes:
    """A tiny real zip, which is what an Android package is."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("AndroidManifest.xml", "not really a manifest")
    return buffer.getvalue()


class InstallerServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "files"
        self.root.mkdir()
        self.staging = Path(self._temp.name) / "install"
        self.files = FilesService(self.root)
        self.service = InstallerService(files=self.files, staging=self.staging)

    def test_a_package_is_found_and_staged(self) -> None:
        (self.root / "app.apk").write_bytes(apk_bytes())
        found = self.service.listing()
        self.assertEqual([item.name for item in found], ["app.apk"])
        staged = self.service.stage(found[0].path)
        self.assertEqual(staged.name, "app.apk")
        self.assertTrue((self.staging / "app.apk").is_file())
        self.assertEqual([item.name for item in self.service.staged()], ["app.apk"])

    def test_a_file_that_is_not_a_zip_is_refused(self) -> None:
        (self.root / "fake.apk").write_bytes(b"this is not a package")
        with self.assertRaises(InstallerError):
            self.service.stage("fake.apk")
        self.assertEqual(self.service.staged(), [])

    def test_a_file_that_is_not_an_apk_is_refused(self) -> None:
        (self.root / "notes.txt").write_bytes(apk_bytes())
        with self.assertRaises(InstallerError):
            self.service.stage("notes.txt")

    def test_an_empty_file_is_refused(self) -> None:
        (self.root / "empty.apk").write_bytes(b"")
        with self.assertRaises(InstallerError):
            self.service.stage("empty.apk")

    def test_a_path_outside_the_file_area_is_refused(self) -> None:
        outside = Path(self._temp.name) / "outside.apk"
        outside.write_bytes(apk_bytes())
        for bad in ("../outside.apk", str(outside), "/etc/passwd"):
            with self.subTest(bad=bad), self.assertRaises(InstallerError):
                self.service.stage(bad)

    def test_the_staged_file_is_private(self) -> None:
        (self.root / "app.apk").write_bytes(apk_bytes())
        self.service.stage("app.apk")
        self.assertEqual((self.staging / "app.apk").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.staging.stat().st_mode & 0o777, 0o700)

    def test_the_list_holds_packages_only(self) -> None:
        (self.root / "app.apk").write_bytes(apk_bytes())
        (self.root / "song.mp3").write_bytes(b"ID3")
        (self.root / "deep").mkdir()
        (self.root / "deep" / "nested.apk").write_bytes(apk_bytes())
        names = sorted(item.name for item in self.service.listing())
        self.assertEqual(names, ["app.apk", "nested.apk"])

    def test_a_package_over_the_cap_is_refused_without_being_read(self) -> None:
        path = self.root / "huge.apk"
        path.write_bytes(apk_bytes())
        with unittest.mock.patch("intelligence.ui.installer.MAX_PACKAGE_BYTES", 4):
            with self.assertRaises(InstallerError):
                self.service.stage("huge.apk")
        self.assertEqual(self.service.staged(), [])

    def test_a_staging_folder_inside_the_file_area_is_not_listed_as_a_package(self) -> None:
        inside = self.root / "staging"
        service = InstallerService(files=self.files, staging=inside)
        (self.root / "app.apk").write_bytes(apk_bytes())
        service.stage("app.apk")
        self.assertEqual([item.name for item in service.listing()], ["app.apk"])

    def test_nothing_is_ever_installed(self) -> None:
        script = (ASSETS / "install.js").read_text(encoding="utf-8")
        for word in ("/api/install/", "installPackage", "pm install"):
            self.assertNotIn(word, script)
        self.assertIn("/api/installer/stage", script)

    def test_the_page_says_the_install_has_not_happened(self) -> None:
        markup = (ASSETS / "install.html").read_text(encoding="utf-8")
        self.assertIn("مفيش تثبيت بيحصل هنا", markup)
        self.assertIn("لسه ما اتبنتش", markup)


class InstallerRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "files"
        self.root.mkdir()
        (self.root / "app.apk").write_bytes(apk_bytes())
        self.server = UiServer(port=0, files=FilesService(self.root),
                               installer=InstallerService(files=FilesService(self.root),
                                                          staging=Path(self._temp.name) / "install"))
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
        with self.get("/install") as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("مثبّت التطبيقات", body)

    def test_the_route_lists_then_stages(self) -> None:
        with self.get("/api/installer") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual([item["name"] for item in payload["packages"]], ["app.apk"])
        self.assertEqual(payload["staged"], [])
        with self.post("/api/installer/stage", {"path": "app.apk"}) as response:
            staged = json.loads(response.read().decode("utf-8"))
        self.assertEqual(staged["name"], "app.apk")
        with self.get("/api/installer") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual([item["name"] for item in payload["staged"]], ["app.apk"])

    def test_staging_something_that_is_not_a_package_is_refused_with_a_reason(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/installer/stage", {"path": "nope.apk"})
        self.assertEqual(caught.exception.code, 400)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/installer/stage",
            data=json.dumps({"path": "app.apk"}).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
