"""The gallery shows what is on the device, and serves nothing else."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from intelligence.ui.apps import AppError, FilesService
from intelligence.ui.media import MAX_ENTRIES, MediaService

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
MP3 = b"ID3" + b"0" * 32


class MediaTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "photo.png").write_bytes(PNG)
        (self.root / "song.mp3").write_bytes(MP3)
        (self.root / "notes.txt").write_text("x", encoding="utf-8")
        (self.root / "deep").mkdir()
        (self.root / "deep" / "another.jpg").write_bytes(PNG)
        self.media = MediaService(files=FilesService(self.root))

    def test_images_are_listed_and_other_files_are_not(self) -> None:
        names = [item.name for item in self.media.listing("image")]
        self.assertIn("photo.png", names)
        self.assertIn("another.jpg", names)
        self.assertNotIn("notes.txt", names)
        self.assertNotIn("song.mp3", names)

    def test_sounds_are_listed_separately(self) -> None:
        names = [item.name for item in self.media.listing("audio")]
        self.assertEqual(names, ["song.mp3"])

    def test_an_unknown_kind_is_refused(self) -> None:
        with self.assertRaises(AppError):
            self.media.listing("video")

    def test_the_listing_is_capped(self) -> None:
        for index in range(MAX_ENTRIES + 20):
            (self.root / f"picture-{index}.png").write_bytes(PNG)
        self.assertLessEqual(len(self.media.listing("image")), MAX_ENTRIES)

    def test_a_file_is_served_with_a_type_this_module_chose(self) -> None:
        target, content_type, size = self.media.open("photo.png")
        self.assertEqual(content_type, "image/png")
        self.assertEqual(size, len(PNG))
        self.assertEqual(target.read_bytes(), PNG)

    def test_a_file_that_is_not_media_is_refused(self) -> None:
        with self.assertRaises(AppError):
            self.media.open("notes.txt")

    def test_a_path_outside_the_folder_is_refused(self) -> None:
        for relative in ("../outside.png", "/etc/passwd", "deep/../../outside.png"):
            with self.subTest(relative=relative), self.assertRaises(AppError):
                self.media.open(relative)

    def test_a_symlink_is_not_followed(self) -> None:
        outside = Path(self._temp.name).parent / "outside.png"
        outside.write_bytes(PNG)
        self.addCleanup(outside.unlink)
        os.symlink(outside, self.root / "link.png")
        names = [item.name for item in self.media.listing("image")]
        self.assertNotIn("link.png", names)
        with self.assertRaises((AppError, FileNotFoundError)):
            self.media.open("link.png")

    def test_a_missing_file_is_not_found(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.media.open("nothing.png")


if __name__ == "__main__":
    unittest.main()
