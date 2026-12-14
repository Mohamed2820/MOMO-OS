"""The calendar keeps the person's own events, privately, and tells the truth."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from intelligence.ui.apps import FilesService
from intelligence.ui.calendar import CALENDAR_NAME, MAX_EVENTS, CalendarError, CalendarService
from intelligence.ui.server import UiServer


class CalendarServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.service = CalendarService(root=self.root)

    def test_an_event_is_stored_and_listed_earliest_first(self) -> None:
        self.service.add("متأخر", "2026-12-15T18:00")
        self.service.add("مبكر", "2026-12-15T09:30", 45, "المكتب")
        titles = [event.title for event in self.service.listing()]
        self.assertEqual(titles, ["مبكر", "متأخر"])

    def test_an_event_survives_a_new_service_on_the_same_folder(self) -> None:
        self.service.add("ثابت", "2026-12-15T09:30")
        again = CalendarService(root=self.root).listing()
        self.assertEqual([event.title for event in again], ["ثابت"])

    def test_a_title_is_required(self) -> None:
        with self.assertRaises(CalendarError):
            self.service.add("   ", "2026-12-15T09:30")

    def test_a_start_that_is_not_a_time_is_refused(self) -> None:
        for bad in ("2026-12-15", "غدًا", "2026-13-40T99:99"):
            with self.subTest(bad=bad), self.assertRaises(CalendarError):
                self.service.add("موعد", bad)

    def test_the_length_stays_inside_a_day(self) -> None:
        for bad in (0, 4, 24 * 60 + 1, "كتير"):
            with self.subTest(bad=bad), self.assertRaises(CalendarError):
                self.service.add("موعد", "2026-12-15T09:30", bad)

    def test_the_file_is_private(self) -> None:
        self.service.add("خاص", "2026-12-15T09:30")
        path = self.root / CALENDAR_NAME
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_an_unreadable_file_is_reported_and_never_overwritten(self) -> None:
        path = self.root / CALENDAR_NAME
        path.write_text("not json at all", encoding="utf-8")
        with self.assertRaises(CalendarError):
            self.service.listing()
        with self.assertRaises(CalendarError):
            self.service.add("موعد", "2026-12-15T09:30")
        self.assertEqual(path.read_text(encoding="utf-8"), "not json at all")

    def test_removing_an_unknown_event_reports_nothing_removed(self) -> None:
        self.assertFalse(self.service.remove(999))

    def test_the_calendar_is_bounded(self) -> None:
        events = [{"id": index, "title": f"موعد {index}", "start": "2026-12-15T09:30",
                   "minutes": 60, "place": ""} for index in range(MAX_EVENTS)]
        (self.root / CALENDAR_NAME).write_text(json.dumps({"events": events}), encoding="utf-8")
        os.chmod(self.root / CALENDAR_NAME, 0o600)
        with self.assertRaises(CalendarError):
            self.service.add("زيادة", "2026-12-15T09:30")

    def test_an_event_written_by_hand_with_a_bad_shape_is_skipped_not_fatal(self) -> None:
        (self.root / CALENDAR_NAME).write_text(
            json.dumps({"events": [{"id": 1, "title": "سليم", "start": "2026-12-15T09:30",
                                    "minutes": 30, "place": ""}, {"nope": True}]}),
            encoding="utf-8")
        self.assertEqual([event.title for event in self.service.listing()], ["سليم"])


class CalendarRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        self.server = UiServer(port=0, files=FilesService(root),
                               calendar=CalendarService(root=root / "private"))
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)

    def post(self, path: str, body: dict[str, object]):
        request = urllib.request.Request(
            self.server.url.rstrip("/") + path,
            data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-MOMO-Write": "1"},
        )
        return urllib.request.urlopen(request, timeout=10)

    def test_the_page_is_arabic_and_right_to_left(self) -> None:
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/calendar", timeout=10) as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("التقويم", body)

    def test_an_event_goes_in_through_the_route_and_comes_back(self) -> None:
        with self.post("/api/calendar/add", {"title": "درس", "start": "2026-12-16T14:00",
                                             "minutes": 90, "place": "الجامعة"}) as response:
            created = json.loads(response.read().decode("utf-8"))
        self.assertEqual(created["title"], "درس")
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/calendar", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["events"][0]["place"], "الجامعة")

    def test_a_bad_start_is_refused_with_a_reason_and_not_stored(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/calendar/add", {"title": "درس", "start": "بكرة"})
        self.assertEqual(caught.exception.code, 400)
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/calendar", timeout=10) as response:
            self.assertEqual(json.loads(response.read().decode("utf-8"))["count"], 0)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/calendar/add",
            data=json.dumps({"title": "درس", "start": "2026-12-16T14:00"}).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)

    def test_removing_an_event_leaves_the_others(self) -> None:
        with self.post("/api/calendar/add", {"title": "أول", "start": "2026-12-16T14:00"}) as response:
            first = json.loads(response.read().decode("utf-8"))
        with self.post("/api/calendar/add", {"title": "تاني", "start": "2026-12-16T16:00"}):
            pass
        with self.post("/api/calendar/remove", {"id": first["id"]}) as response:
            self.assertTrue(json.loads(response.read().decode("utf-8"))["removed"])
        with urllib.request.urlopen(self.server.url.rstrip("/") + "/api/calendar", timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual([event["title"] for event in payload["events"]], ["تاني"])


if __name__ == "__main__":
    unittest.main()
