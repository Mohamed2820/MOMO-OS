"""Mail accounts and their passwords, kept apart and kept private."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from intelligence.mail.store import MAX_ACCOUNTS, MailError, MailStore

PASSWORD = "made-up-app-password-1234"


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "mail"
        self.store = MailStore(self.root)

    def add(self, address: str = "someone@example.com") -> object:
        return self.store.add(address=address, host="imap.example.com", port=993,
                              username=address, password=PASSWORD)

    def test_an_account_is_stored_without_its_password_in_the_list(self) -> None:
        account = self.add()
        self.assertTrue(account.password_present)
        listing = (self.root / "accounts.json").read_text(encoding="utf-8")
        self.assertNotIn(PASSWORD, listing)
        self.assertEqual((self.root / "accounts.json").stat().st_mode & 0o777, 0o600)

    def test_the_password_file_is_private_and_sealed(self) -> None:
        account = self.add()
        path = self.root / "secrets" / "mail" / f"{account.id}.key"
        raw = path.read_text(encoding="utf-8")
        self.assertNotIn(PASSWORD, raw)
        self.assertIn("AES-256-GCM", raw)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.store.password(account.id), PASSWORD)

    def test_the_account_list_never_carries_the_password(self) -> None:
        self.add()
        described = json.dumps([account.as_json() for account in self.store.accounts()])
        self.assertNotIn(PASSWORD, described)
        self.assertIn('"password_present": true', described)

    def test_a_bad_address_host_or_port_is_refused(self) -> None:
        for address, host, port in (("nope", "imap.example.com", 993),
                                    ("a@b.co", "bad host", 993),
                                    ("a@b.co", "imap.example.com", 0),
                                    ("a@b.co", "imap.example.com", 70000)):
            with self.subTest(address=address, host=host, port=port), \
                    self.assertRaises(MailError):
                self.store.add(address=address, host=host, port=port,
                               username=address, password=PASSWORD)

    def test_an_empty_password_is_refused(self) -> None:
        with self.assertRaises(MailError):
            self.store.add(address="a@b.co", host="imap.example.com", port=993,
                           username="a@b.co", password="  ")

    def test_the_same_address_is_not_added_twice(self) -> None:
        self.add()
        with self.assertRaises(MailError):
            self.add()

    def test_the_account_count_is_capped(self) -> None:
        for index in range(MAX_ACCOUNTS):
            self.add(f"person{index}@example.com")
        with self.assertRaises(MailError):
            self.add("onemore@example.com")

    def test_removing_an_account_removes_its_password(self) -> None:
        account = self.add()
        self.store.remove(account.id)
        self.assertEqual(self.store.accounts(), [])
        self.assertFalse((self.root / "secrets" / "mail" / f"{account.id}.key").exists())

    def test_a_plaintext_password_is_sealed_on_the_next_read(self) -> None:
        account = self.add()
        path = self.root / "secrets" / "mail" / f"{account.id}.key"
        path.write_text(PASSWORD, encoding="utf-8")
        self.assertEqual(self.store.password(account.id), PASSWORD)
        self.assertNotIn(PASSWORD, path.read_text(encoding="utf-8"))

    def test_the_password_is_read_back_only_for_a_connection(self) -> None:
        account = self.add()
        self.assertEqual(self.store.password(account.id), PASSWORD)
        with self.assertRaises(MailError):
            self.store.password("acct-9-nobody")

    def test_an_account_id_cannot_walk_out_of_the_folder(self) -> None:
        with self.assertRaises(MailError):
            self.store.password("../../etc/passwd")

    def test_a_loose_directory_is_tightened(self) -> None:
        loose = Path(self._temp.name) / "loose"
        loose.mkdir()
        os.chmod(loose, 0o755)
        MailStore(loose)
        self.assertEqual(loose.stat().st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main()
