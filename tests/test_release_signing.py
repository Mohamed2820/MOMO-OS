"""The release key is used from outside the tree, or the build refuses to sign."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools/sign_android_release.py"
ALLOW_SKIP = os.environ.get("MOMO_ALLOW_SKIP") == "1"
KEYTOOL = shutil.which("keytool")
THROWAWAY_PASSWORD = "throwaway-test-password"


def run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    merged = {key: value for key, value in os.environ.items()
              if key not in {"MOMO_KEYSTORE", "MOMO_KEYSTORE_PASSWORD_FILE", "MOMO_KEYSTORE_ALIAS"}}
    merged.update(env)
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=300, env=merged,
    )


def make_keystore(directory: Path) -> tuple[Path, Path]:
    """A throwaway PKCS12 keystore, made only to exercise the checks."""
    keystore = directory / "throwaway.p12"
    password = directory / "throwaway.pass"
    password.write_text(THROWAWAY_PASSWORD, encoding="utf-8")
    password.chmod(0o600)
    result = subprocess.run(
        [KEYTOOL, "-genkeypair", "-storetype", "PKCS12", "-keystore", str(keystore),
         "-alias", "momo-release", "-keyalg", "RSA", "-keysize", "2048", "-validity", "1",
         "-dname", "CN=MOMO Test Only", "-storepass:file", str(password),
         "-keypass:file", str(password), "-noprompt"],
        capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0:
        raise AssertionError(f"keytool could not make a throwaway keystore: {result.stderr}")
    return keystore, password


class RefusalTests(unittest.TestCase):
    def test_no_keystore_variable_refuses(self) -> None:
        result = run({}, "--fingerprint-only")
        self.assertEqual(result.returncode, 2)
        self.assertIn("MOMO_KEYSTORE is not set", result.stderr)

    def test_no_password_file_variable_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            keystore = Path(directory) / "k.p12"
            keystore.write_bytes(b"not a keystore")
            result = run({"MOMO_KEYSTORE": str(keystore)}, "--fingerprint-only")
        self.assertEqual(result.returncode, 2)
        self.assertIn("MOMO_KEYSTORE_PASSWORD_FILE is not set", result.stderr)

    def test_a_keystore_inside_the_repository_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            password = Path(directory) / "k.pass"
            password.write_text("x", encoding="utf-8")
            password.chmod(0o600)
            inside = ROOT / "release-key.p12"
            inside.write_bytes(b"not a keystore")
            try:
                result = run({"MOMO_KEYSTORE": str(inside),
                              "MOMO_KEYSTORE_PASSWORD_FILE": str(password)}, "--fingerprint-only")
            finally:
                inside.unlink(missing_ok=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("inside the repository", result.stderr)

    def test_a_world_readable_password_file_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            keystore = Path(directory) / "k.p12"
            keystore.write_bytes(b"not a keystore")
            password = Path(directory) / "k.pass"
            password.write_text("x", encoding="utf-8")
            password.chmod(0o644)
            result = run({"MOMO_KEYSTORE": str(keystore),
                          "MOMO_KEYSTORE_PASSWORD_FILE": str(password)}, "--fingerprint-only")
        self.assertEqual(result.returncode, 2)
        self.assertIn("must be 0600", result.stderr)


class KeystoreTests(unittest.TestCase):
    def setUp(self) -> None:
        if KEYTOOL is None:
            if ALLOW_SKIP:
                print("SKIPPED (allowed in this job): keytool is not installed", flush=True)
                self.skipTest("keytool is not installed")
            self.fail("this job must exercise the keystore path; install a JDK")

    def test_a_keystore_opens_and_reports_its_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            keystore, password = make_keystore(Path(directory))
            result = run({"MOMO_KEYSTORE": str(keystore),
                          "MOMO_KEYSTORE_PASSWORD_FILE": str(password)}, "--fingerprint-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("certificate sha256:", result.stdout)
        self.assertNotIn(THROWAWAY_PASSWORD, result.stdout)
        self.assertNotIn(THROWAWAY_PASSWORD, result.stderr)

    def test_a_wrong_password_is_refused_and_never_echoed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            keystore, password = make_keystore(Path(directory))
            password.write_text("the-wrong-password", encoding="utf-8")
            password.chmod(0o600)
            result = run({"MOMO_KEYSTORE": str(keystore),
                          "MOMO_KEYSTORE_PASSWORD_FILE": str(password)}, "--fingerprint-only")
        self.assertEqual(result.returncode, 2)
        self.assertIn("did not open", result.stderr)
        self.assertNotIn("the-wrong-password", result.stderr)


if __name__ == "__main__":
    unittest.main()
