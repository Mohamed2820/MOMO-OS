"""A mail password at rest is sealed, and a tampered one is refused."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from intelligence.mail.secrets import (
    Envelope,
    FileKeyProvider,
    PlatformKeyProvider,
    SecretBox,
    SecretError,
)

SECRET = "made-up-sealed-password-1234"


class BoxTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.box = SecretBox(FileKeyProvider(self.root))

    def test_a_sealed_secret_opens_again(self) -> None:
        sealed = self.box.seal(SECRET)
        self.assertNotIn(SECRET.encode("utf-8"), sealed)
        self.assertEqual(self.box.open(sealed), SECRET)

    def test_the_envelope_names_its_algorithm_and_version(self) -> None:
        sealed = json.loads(self.box.seal(SECRET).decode("utf-8"))
        self.assertEqual(sealed["v"], 1)
        self.assertEqual(sealed["alg"], "AES-256-GCM")
        self.assertIn("nonce", sealed)
        self.assertIn("ct", sealed)

    def test_two_seals_of_one_secret_differ(self) -> None:
        self.assertNotEqual(self.box.seal(SECRET), self.box.seal(SECRET))

    def test_a_tampered_ciphertext_is_refused(self) -> None:
        sealed = json.loads(self.box.seal(SECRET).decode("utf-8"))
        sealed["ct"] = "A" * len(sealed["ct"])
        with self.assertRaises(SecretError):
            self.box.open(json.dumps(sealed).encode("utf-8"))

    def test_an_envelope_with_the_wrong_algorithm_is_not_read_as_one(self) -> None:
        self.assertIsNone(Envelope.parse(b'{"v": 1, "alg": "ROT13", "nonce": "AA", "ct": "BB"}'))

    def test_a_legacy_plaintext_secret_is_read_as_text(self) -> None:
        self.assertEqual(self.box.open(SECRET.encode("utf-8")), SECRET)

    def test_the_key_file_is_private_and_kept_apart(self) -> None:
        self.box.seal(SECRET)
        key_file = self.root / "device.key"
        self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(key_file.read_bytes()), 32)

    def test_a_platform_key_is_used_when_one_is_offered(self) -> None:
        box = SecretBox(PlatformKeyProvider(lambda: os.urandom(32)))
        self.assertEqual(box.open(box.seal(SECRET)), SECRET)
        self.assertEqual(box.kind, "platform")

    def test_a_platform_key_that_is_too_short_is_refused(self) -> None:
        box = SecretBox(PlatformKeyProvider(lambda: b"short"))
        with self.assertRaises(SecretError):
            box.seal(SECRET)

    def test_sealing_nothing_is_refused(self) -> None:
        with self.assertRaises(SecretError):
            self.box.seal("")


if __name__ == "__main__":
    unittest.main()
