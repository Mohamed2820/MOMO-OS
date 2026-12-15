"""An image is downloaded only with a yes, and only when it matches its hash."""
from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from intelligence.compat.image import MAX_IMAGE_BYTES, MIN_IMAGE_BYTES, ImageError, ImagePlan, check, download, verify

PAYLOAD = b"x" * (MIN_IMAGE_BYTES + 1024)
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()
PLAN = ImagePlan(url="https://example.com/android.img", sha256=DIGEST,
                 bytes=len(PAYLOAD), name="android.img")


class PlanTests(unittest.TestCase):
    def test_a_good_plan_has_no_problems(self) -> None:
        self.assertEqual(check(PLAN), [])

    def test_only_https_is_accepted(self) -> None:
        for bad in ("http://example.com/x.img", "ftp://example.com/x.img", "example.com/x.img", ""):
            with self.subTest(bad=bad):
                self.assertIn("url", check(ImagePlan(url=bad, sha256=DIGEST, bytes=MIN_IMAGE_BYTES)))

    def test_the_hash_must_be_a_real_digest(self) -> None:
        for bad in ("", "abc", DIGEST[:-1], "z" * 64):
            with self.subTest(bad=bad):
                self.assertIn("sha256", check(ImagePlan(url=PLAN.url, sha256=bad,
                                                        bytes=MIN_IMAGE_BYTES)))

    def test_a_name_is_a_name_not_a_path(self) -> None:
        for bad in ("../x.img", "a/b.img", "", "-x.img", "x" * 200):
            with self.subTest(bad=bad):
                self.assertIn("name", check(ImagePlan(url=PLAN.url, sha256=DIGEST, name=bad)))

    def test_the_size_is_bounded(self) -> None:
        self.assertIn("bytes", check(ImagePlan(url=PLAN.url, sha256=DIGEST, bytes=1024)))
        self.assertIn("bytes", check(ImagePlan(url=PLAN.url, sha256=DIGEST,
                                               bytes=MAX_IMAGE_BYTES + 1)))

    def test_an_unknown_size_is_allowed_and_capped_at_download(self) -> None:
        self.assertEqual(check(ImagePlan(url=PLAN.url, sha256=DIGEST, bytes=0)), [])


class DownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "android"

    def opener(self, payload: bytes):
        return lambda url: io.BytesIO(payload)

    def test_nothing_is_downloaded_without_the_owners_yes(self) -> None:
        with self.assertRaises(ImageError) as caught:
            download(PLAN, root=self.root, opener=self.opener(PAYLOAD))
        self.assertIn("موافقة", str(caught.exception))
        self.assertFalse(self.root.exists())

    def test_a_yes_downloads_a_matching_image_privately(self) -> None:
        path = download(PLAN, root=self.root, approved=True, opener=self.opener(PAYLOAD))
        self.assertEqual(path, self.root / "android.img")
        self.assertEqual(path.stat().st_size, len(PAYLOAD))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        self.assertTrue(verify(path, PLAN))

    def test_a_wrong_hash_leaves_nothing_behind(self) -> None:
        plan = ImagePlan(url=PLAN.url, sha256="0" * 64, bytes=len(PAYLOAD), name="android.img")
        with self.assertRaises(ImageError) as caught:
            download(plan, root=self.root, approved=True, opener=self.opener(PAYLOAD))
        self.assertIn("مش مطابقة", str(caught.exception))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_stream_longer_than_the_plan_is_stopped(self) -> None:
        plan = ImagePlan(url=PLAN.url, sha256=DIGEST, bytes=MIN_IMAGE_BYTES, name="android.img")
        with self.assertRaises(ImageError):
            download(plan, root=self.root, approved=True, opener=self.opener(PAYLOAD))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_an_empty_stream_is_refused(self) -> None:
        plan = ImagePlan(url=PLAN.url, sha256=hashlib.sha256(b"").hexdigest(), name="android.img")
        with self.assertRaises(ImageError):
            download(plan, root=self.root, approved=True, opener=self.opener(b""))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_bad_plan_is_refused_even_with_a_yes(self) -> None:
        plan = ImagePlan(url="http://example.com/x.img", sha256=DIGEST, name="android.img")
        with self.assertRaises(ImageError):
            download(plan, root=self.root, approved=True, opener=self.opener(PAYLOAD))

    def test_verify_says_no_for_a_missing_file(self) -> None:
        self.assertFalse(verify(self.root / "nothing.img", PLAN))

    def test_a_second_download_replaces_the_file_atomically(self) -> None:
        download(PLAN, root=self.root, approved=True, opener=self.opener(PAYLOAD))
        download(PLAN, root=self.root, approved=True, opener=self.opener(PAYLOAD))
        self.assertEqual([item.name for item in self.root.iterdir()], ["android.img"])

    def test_nothing_here_starts_a_container(self) -> None:
        source = Path(__import__("intelligence.compat.image", fromlist=["x"]).__file__).read_text(
            encoding="utf-8")
        for forbidden in ("subprocess", "os.system", "lxc-start", "mount("):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
