"""The address book stays on the device, private, and says why it refuses."""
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
from intelligence.ui.contacts import CONTACTS_NAME, MAX_CONTACTS, ContactsError, ContactsService
from intelligence.ui.server import UiServer


class ContactsServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.service = ContactsService(root=self.root)

    def test_a_contact_is_stored_and_listed_by_name(self) -> None:
        self.service.add("سمير", "+201000000001")
        self.service.add("أحمد", "+201000000002")
        self.assertEqual([contact.name for contact in self.service.listing()], ["أحمد", "سمير"])

    def test_a_contact_survives_a_new_service_on_the_same_folder(self) -> None:
        self.service.add("سمير", "01000000001", "s@example.com", "جار")
        again = ContactsService(root=self.root).listing()
        self.assertEqual(again[0].email, "s@example.com")
        self.assertEqual(again[0].note, "جار")

    def test_a_name_is_required(self) -> None:
        with self.assertRaises(ContactsError):
            self.service.add("  ")

    def test_a_number_that_is_not_a_number_is_refused(self) -> None:
        for bad in ("اتصل بيا", "+20<script>", "12", "1" * 40):
            with self.subTest(bad=bad), self.assertRaises(ContactsError):
                self.service.add("سمير", bad)

    def test_a_number_with_spaces_and_dashes_is_accepted(self) -> None:
        contact = self.service.add("سمير", "+20 101 567-8491")
        self.assertEqual(contact.phone, "+20 101 567-8491")

    def test_an_address_without_a_shape_is_refused(self) -> None:
        for bad in ("مش إيميل", "a@b", "a b@example.com"):
            with self.subTest(bad=bad), self.assertRaises(ContactsError):
                self.service.add("سمير", "", bad)

    def test_search_finds_by_name_number_or_address(self) -> None:
        self.service.add("سمير", "+201000000001", "samir@example.com")
        self.service.add("أحمد", "+201000000002", "ahmed@example.com")
        self.assertEqual([c.name for c in self.service.search("سمير")], ["سمير"])
        self.assertEqual([c.name for c in self.service.search("0002")], ["أحمد"])
        self.assertEqual([c.name for c in self.service.search("ahmed@")], ["أحمد"])
        self.assertEqual(self.service.search(""), [])

    def test_the_file_is_private(self) -> None:
        self.service.add("سمير")
        path = self.root / CONTACTS_NAME
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)

    def test_an_unreadable_file_is_reported_and_never_overwritten(self) -> None:
        path = self.root / CONTACTS_NAME
        path.write_text("broken", encoding="utf-8")
        with self.assertRaises(ContactsError):
            self.service.add("سمير")
        self.assertEqual(path.read_text(encoding="utf-8"), "broken")

    def test_the_book_is_bounded(self) -> None:
        items = [{"id": index, "name": f"شخص {index}", "phone": "", "email": "", "note": ""}
                 for index in range(MAX_CONTACTS)]
        (self.root / CONTACTS_NAME).write_text(json.dumps({"contacts": items}), encoding="utf-8")
        os.chmod(self.root / CONTACTS_NAME, 0o600)
        with self.assertRaises(ContactsError):
            self.service.add("زيادة")

    def test_removing_an_unknown_contact_reports_nothing_removed(self) -> None:
        self.assertFalse(self.service.remove(7))


class ContactsRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        root = Path(self._temp.name)
        self.server = UiServer(port=0, files=FilesService(root),
                               contacts=ContactsService(root=root / "private"))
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
        with self.get("/contacts") as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn('dir="rtl"', body)
            self.assertIn("جهات الاتصال", body)

    def test_a_contact_goes_in_through_the_route_and_the_search_finds_it(self) -> None:
        with self.post("/api/contacts/add", {"name": "سمير", "phone": "+201000000001",
                                             "email": "s@example.com"}) as response:
            created = json.loads(response.read().decode("utf-8"))
        self.assertEqual(created["name"], "سمير")
        with self.get("/api/contacts?q=" + urllib.parse.quote("سمير")) as response:
            payload = json.loads(response.read().decode("utf-8"))
        self.assertEqual(payload["count"], 1)

    def test_a_bad_number_is_refused_with_a_reason_and_not_stored(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post("/api/contacts/add", {"name": "سمير", "phone": "اتصل بيا"})
        self.assertEqual(caught.exception.code, 400)
        with self.get("/api/contacts") as response:
            self.assertEqual(json.loads(response.read().decode("utf-8"))["count"], 0)

    def test_a_write_without_the_page_header_is_refused(self) -> None:
        request = urllib.request.Request(
            self.server.url.rstrip("/") + "/api/contacts/add",
            data=json.dumps({"name": "سمير"}).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(caught.exception.code, 403)

    def test_removing_a_contact_leaves_the_others(self) -> None:
        with self.post("/api/contacts/add", {"name": "أول"}) as response:
            first = json.loads(response.read().decode("utf-8"))
        with self.post("/api/contacts/add", {"name": "تاني"}):
            pass
        with self.post("/api/contacts/remove", {"id": first["id"]}) as response:
            self.assertTrue(json.loads(response.read().decode("utf-8"))["removed"])
        with self.get("/api/contacts") as response:
            self.assertEqual([c["name"] for c in json.loads(response.read().decode("utf-8"))["contacts"]],
                             ["تاني"])


if __name__ == "__main__":
    unittest.main()
