"""Notes stay on the device, private, and a bad file is never overwritten."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from intelligence.ui.apps import FilesService
from intelligence.ui.notes import MAX_BODY_TEXT, MAX_NOTES, NOTES_NAME, NotesError, NotesService
from intelligence.ui.server import UiServer


class NotesServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.now = [1000.0]
        self.service = NotesService(root=self.root, clock=lambda: self.now[0])

    def test_a_note_is_stored_and_read_back(self) -> None:
        note = self.service.save("مشتريات", "لبن وخبز")
        self.assertEqual((note.title, note.body), ("مشتريات", "لبن وخبز"))
        again = NotesService(root=self.root).listing()
        self.assertEqual([item.title for item in again], ["مشتريات"])

    def test_a_title_is_required(self) -> None:
        with self.assertRaises(NotesError):
            self.service.save("   ", "نص")

    def test_a_body_over_the_cap_is_refused(self) -> None:
        with self.assertRaises(NotesError):
            self.service.save("عنوان", "x" * (MAX_BODY_TEXT + 1))

    def test_the_newest_note_comes_first(self) -> None:
        self.service.save("أول")
        self.now[0] = 2000.0
        self.service.save("تاني")
        self.assertEqual([note.title for note in self.service.listing()], ["تاني", "أول"])

    def test_saving_with_an_id_replaces_that_note(self) -> None:
        note = self.service.save("قديم", "نص")
        self.now[0] = 3000.0
        self.service.save("جديد", "نص تاني", note_id=note.id)
        notes = self.service.listing()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].title, "جديد")
        self.assertEqual(notes[0].id, note.id)

    def test_saving_an_id_that_does_not_exist_is_refused(self) -> None:
        with self.assertRaises(NotesError):
            self.service.save("عنوان", note_id=99)

    def test_search_reads_the_title_and_the_body(self) -> None:
        self.service.save("مشتريات", "لبن وخبز")
        self.service.save("شغل", "تقرير الأسبوع")
        self.assertEqual([n.title for n in self.service.search("لبن")], ["مشتريات"])
        self.assertEqual([n.title for n in self.service.search("تقرير")], ["شغل"])
        self.assertEqual(self.service.search(""), [])

    def test_the_file_is_private(self) -> None:
        self.service.save("خاص")
        path = self.root / NOTES_NAME
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_an_unreadable_file_is_reported_and_never_overwritten(self) -> None:
        path = self.root / NOTES_NAME
        path.write_text("not json", encoding="utf-8")
        with self.assertRaises(NotesError):
            self.service.save("عنوان")
        self.assertEqual(path.read_text(encoding="utf-8"), "not json")

    def test_the_list_is_bounded(self) -> None:
        items = [{"id": index, "title": f"ملاحظة {index}", "body": "", "updated": "2026"}
                 for index in range(MAX_NOTES)]
        (self.root / NOTES_NAME).write_text(json.dumps({"notes": items}), encoding="utf-8")
        os.chmod(self.root / NOTES_NAME, 0o600)
        with self.assertRaises(NotesError):
            self.service.save("زيادة")

    def test_a_malformed_entry_is_skipped_not_fatal(self) -> None:
        (self.root / NOTES_NAME).write_text(
            json.dumps({"notes": [{"id": 1, "title": "سليمة", "body": "", "updated": "2026"},
                                  {"nope": 1}]}), encoding="utf-8")
        self.assertEqual([note.title for note in self.service.listing()], ["سليمة"])


class NotesRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        self.server = UiServer(port=0, files=FilesService(root),
                               notes=NotesService(root=root / "private"))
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
        with self.get("/notes") as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("الملاحظات", body)

    def test_a_note_goes_in_and_comes_back(self) -> None:
        with self.post("/api/notes/save", {"title": "فكرة", "body": "اكتب حاجة"}) as response:
            created = json.loads(response.read().decode("utf-8"))
        self.assertEqual(created["title"], "فكرة")
        with self.get("/api/notes") as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["notes"][0]["body"], "اكتب حاجة")

    def test_search_finds_it(self) -> None:
        with self.post("/api/notes/save", {"title": "فكرة", "body": "اكتب حاجة"}):
            pass
        with self.get("/api/notes?q=" + urllib.parse.quote("حاجة")) as response:
            self.assertEqual(json.loads(response.read().decode("utf-8"))["count"], 1)

    def test_a_note_without_a_title_is_refused_with_a_reason(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/notes/save", {"title": "  ", "body": "نص"})
        self.assertEqual(caught.exception.code, 400)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/notes/save",
            data=json.dumps({"title": "فكرة"}).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)

    def test_removing_a_note_leaves_the_others(self) -> None:
        with self.post("/api/notes/save", {"title": "أول"}) as response:
            first = json.loads(response.read().decode("utf-8"))
        with self.post("/api/notes/save", {"title": "تاني"}):
            pass
        with self.post("/api/notes/remove", {"id": first["id"]}) as response:
            self.assertTrue(json.loads(response.read().decode("utf-8"))["removed"])
        with self.get("/api/notes") as response:
            self.assertEqual([n["title"] for n in json.loads(response.read().decode("utf-8"))["notes"]],
                             ["تاني"])


if __name__ == "__main__":
    unittest.main()
