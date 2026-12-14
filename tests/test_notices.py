"""Notices are bounded, local, and plain text."""
from __future__ import annotations

import unittest

from intelligence.ui.notices import MAX_NOTICES, NoticeError, NoticeService


class NoticeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = NoticeService()

    def test_a_notice_is_listed_newest_first(self) -> None:
        self.service.post("الأول")
        self.service.post("التاني")
        titles = [notice.title for notice in self.service.listing()]
        self.assertEqual(titles, ["التاني", "الأول"])

    def test_a_notice_needs_a_title(self) -> None:
        with self.assertRaises(NoticeError):
            self.service.post("   ")

    def test_a_notice_that_is_too_long_is_refused(self) -> None:
        with self.assertRaises(NoticeError):
            self.service.post("x" * 500)

    def test_an_unknown_level_is_refused(self) -> None:
        with self.assertRaises(NoticeError):
            self.service.post("عنوان", level="critical")

    def test_the_list_is_bounded(self) -> None:
        for index in range(MAX_NOTICES + 10):
            self.service.post(f"إشعار {index}")
        self.assertEqual(self.service.unread(), MAX_NOTICES)
        self.assertEqual(self.service.listing(1000)[0].title, f"إشعار {MAX_NOTICES + 9}")

    def test_dismissing_one_notice_removes_it(self) -> None:
        notice = self.service.post("واحد")
        self.assertTrue(self.service.dismiss(notice.id))
        self.assertFalse(self.service.dismiss(notice.id))
        self.assertEqual(self.service.unread(), 0)

    def test_clearing_removes_everything_and_says_how_many(self) -> None:
        self.service.post("واحد")
        self.service.post("اتنين")
        self.assertEqual(self.service.clear(), 2)
        self.assertEqual(self.service.listing(), [])

    def test_markup_in_a_notice_stays_text(self) -> None:
        notice = self.service.post("<script>alert(1)</script>")
        self.assertEqual(notice.title, "<script>alert(1)</script>")
        self.assertNotIn("<b>", notice.as_json()["title"])

    def test_a_notice_carries_its_source_and_level(self) -> None:
        notice = self.service.post("خلص", "ls", source="terminal", level="warn")
        self.assertEqual(notice.source, "terminal")
        self.assertEqual(notice.level, "warn")
        self.assertTrue(notice.at.endswith("+00:00"))


if __name__ == "__main__":
    unittest.main()
