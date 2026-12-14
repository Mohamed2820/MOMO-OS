"""The player stands on the gallery's own list and the gallery's own bytes."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

from intelligence.ui.apps import FilesService
from intelligence.ui.server import ASSETS, UiServer


class MusicPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "song.mp3").write_bytes(b"ID3" + b"\x00" * 32)
        (self.root / "note.txt").write_text("not audio", encoding="utf-8")
        self.server = UiServer(port=0, files=FilesService(self.root))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def get(self, path: str):
        return urllib.request.urlopen(self.server.url.rstrip("/") + path, timeout=10)

    def test_the_page_is_arabic_and_right_to_left(self) -> None:
        with self.get("/music") as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("الموسيقى", body)

    def test_the_list_the_player_uses_holds_the_audio_and_not_the_rest(self) -> None:
        with self.get("/api/media/list?kind=audio") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual([item["name"] for item in payload["items"]], ["song.mp3"])

    def test_the_bytes_come_from_the_gallery_route_with_an_audio_type(self) -> None:
        with self.get("/api/media/list?kind=audio") as response:
            payload = json.loads(response.read().decode("utf-8"))
        path = payload["items"][0]["path"]
        with self.get("/media/file?path=" + urllib.parse.quote(path)) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers.get("Content-Type"), "audio/mpeg")
            self.assertEqual(len(response.read()), 35)

    def test_the_page_calls_only_those_two_endpoints(self) -> None:
        script = (ASSETS / "music.js").read_text(encoding="utf-8")
        self.assertIn("/api/media/list?kind=audio", script)
        self.assertIn("/media/file?path=", script)
        self.assertNotIn("/api/music", script)
        self.assertNotIn("fetch(", script)

    def test_the_page_has_no_inline_script(self) -> None:
        markup = (ASSETS / "music.html").read_text(encoding="utf-8")
        self.assertNotIn("<script>", markup)


if __name__ == "__main__":
    unittest.main()
