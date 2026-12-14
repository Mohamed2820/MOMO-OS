"""The person's own key: stored private, never read back out."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from intelligence.ui.settings import SettingsError, SettingsService

KEY = "gsk_test_key_do_not_leak_1234567890"


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / ".momo"
        self.service = SettingsService(self.root)

    def test_a_key_is_stored_in_a_private_file(self) -> None:
        self.service.save(provider="groq", model="openai/gpt-oss-120b", key=KEY)
        key_file = self.root / "secrets" / "groq.key"
        self.assertTrue(key_file.is_file())
        self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(key_file.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(key_file.read_text(encoding="utf-8"), KEY)

    def test_the_state_says_a_key_exists_and_never_what_it_is(self) -> None:
        self.service.save(provider="groq", key=KEY)
        described = self.service.state().as_json()
        self.assertTrue(described["key_present"])
        self.assertNotIn(KEY, json.dumps(described))
        self.assertEqual(described["provider"], "groq")

    def test_the_settings_file_is_private_and_holds_the_choice(self) -> None:
        self.service.save(provider="gemini", model="gemini-2.0-flash", zone="Africa/Cairo")
        settings = self.root / "settings.json"
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
        stored = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(stored["provider"], "gemini")
        self.assertEqual(stored["model"], "gemini-2.0-flash")
        self.assertEqual(stored["zone"], "Africa/Cairo")
        self.assertNotIn(KEY, json.dumps(stored))

    def test_the_key_never_lands_in_the_settings_file(self) -> None:
        self.service.save(provider="groq", key=KEY)
        self.assertNotIn(KEY, (self.root / "settings.json").read_text(encoding="utf-8"))

    def test_an_unknown_provider_is_refused(self) -> None:
        with self.assertRaises(SettingsError):
            self.service.save(provider="nope", key=KEY)

    def test_an_empty_or_spaced_key_is_refused(self) -> None:
        for key in ("", "   ", "two words"):
            with self.subTest(key=key), self.assertRaises(SettingsError):
                self.service.save(provider="groq", key=key)

    def test_an_over_long_key_is_refused(self) -> None:
        with self.assertRaises(SettingsError):
            self.service.save(provider="groq", key="k" * 5000)

    def test_clearing_the_key_leaves_nothing_behind(self) -> None:
        self.service.save(provider="groq", key=KEY)
        after = self.service.clear_key("groq")
        self.assertFalse(after.key_present)
        self.assertFalse((self.root / "secrets" / "groq.key").exists())

    def test_a_loose_directory_is_tightened_on_the_way_in(self) -> None:
        loose = Path(self._temp.name) / "loose"
        loose.mkdir()
        os.chmod(loose, 0o755)
        SettingsService(loose)
        self.assertEqual(loose.stat().st_mode & 0o777, 0o700)

    def test_a_path_that_cannot_be_made_private_is_a_refusal(self) -> None:
        closed = Path(self._temp.name) / "closed"
        closed.mkdir()
        os.chmod(closed, 0o500)
        self.addCleanup(os.chmod, closed, 0o700)
        with self.assertRaises(SettingsError):
            SettingsService(closed / "inside")

    def test_the_zone_is_kept_or_refused_to_utc(self) -> None:
        self.service.save(zone="Not/AZone")
        self.assertEqual(self.service.state().zone, "UTC")


if __name__ == "__main__":
    unittest.main()
