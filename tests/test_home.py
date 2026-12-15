"""The launcher: the applications, and one bounded local search."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from intelligence.ui.apps import FilesService
from intelligence.ui.home import APPLICATIONS, MAX_RESULTS, HomeService


class HomeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "تقرير.pdf").write_text("x", encoding="utf-8")
        (self.root / "notes.txt").write_text("x", encoding="utf-8")
        (self.root / "deep").mkdir()
        (self.root / "deep" / "notes-deep.txt").write_text("x", encoding="utf-8")
        self.home = HomeService(files=FilesService(self.root))

    def test_the_applications_are_the_system_ones(self) -> None:
        names = [app.name for app in self.home.apps()]
        for expected in ("الملفات", "الوقت", "المتصفح", "التيرمينال", "الإعدادات"):
            self.assertIn(expected, names)

    def test_a_search_finds_an_application_by_its_arabic_name(self) -> None:
        hits = self.home.search("المتصفح")
        self.assertEqual(hits[0].kind, "app")
        self.assertEqual(hits[0].href, "/browser")

    def test_a_search_finds_an_application_by_an_english_keyword(self) -> None:
        hits = self.home.search("terminal")
        self.assertTrue(any(hit.href == "/terminal" for hit in hits))

    def test_a_search_finds_a_file_by_name(self) -> None:
        hits = self.home.search("notes")
        names = [hit.name for hit in hits]
        self.assertIn("notes.txt", names)
        self.assertIn("notes-deep.txt", names)

    def test_an_arabic_file_name_is_found(self) -> None:
        hits = self.home.search("تقرير")
        self.assertEqual(hits[0].name, "تقرير.pdf")

    def test_an_empty_or_huge_query_returns_nothing(self) -> None:
        self.assertEqual(self.home.search(""), [])
        self.assertEqual(self.home.search("   "), [])
        self.assertEqual(self.home.search("x" * 500), [])

    def test_results_are_capped(self) -> None:
        for index in range(40):
            (self.root / f"match-{index}.txt").write_text("x", encoding="utf-8")
        self.assertLessEqual(len(self.home.search("match", limit=100)), MAX_RESULTS)

    def test_a_symlink_is_never_followed_out_of_the_folder(self) -> None:
        outside = Path(self._temp.name).parent / "outside-secret.txt"
        outside.write_text("secret", encoding="utf-8")
        self.addCleanup(outside.unlink)
        os.symlink(outside, self.root / "link-secret.txt")
        hits = self.home.search("outside-secret")
        self.assertEqual(hits, [])

    def test_a_missing_folder_still_answers_the_applications(self) -> None:
        home = HomeService(files=FilesService(self.root / "absent"))
        self.assertTrue(home.apps())
        self.assertEqual(home.search("nothing-here"), [])

    def test_every_application_has_a_page(self) -> None:
        pages = {app.href for app in APPLICATIONS}
        self.assertEqual(pages, {"/files", "/clock", "/browser", "/terminal", "/settings",
                                 "/calendar", "/contacts", "/camera",
                                 "/calculator", "/notes",
                                 "/music", "/install",
                                 "/android"})


if __name__ == "__main__":
    unittest.main()
