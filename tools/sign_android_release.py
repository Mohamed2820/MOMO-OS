#!/usr/bin/env python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Sign a release artifact with the MOMO-OS keystore, without holding the key.

The keystore and its password are never in this repository and never in the
build environment's plain files:

- ``MOMO_KEYSTORE`` names the keystore file, which lives outside the working
  tree with mode 0600.
- ``MOMO_KEYSTORE_PASSWORD_FILE`` names a 0600 file the vault materialises for
  the length of one build and that the build deletes afterwards.

The script refuses to run when either is missing, when the keystore sits inside
the repository, when the password file is readable by anyone else, or when the
keystore does not open with the supplied password. It prints the certificate
fingerprint and nothing else: the password never reaches stdout, a log line or
an argument list.

    MOMO_KEYSTORE=/home/sandbox/.momo/keys/momo-release.p12 \\
    MOMO_KEYSTORE_PASSWORD_FILE=/home/sandbox/.momo/run/ks.pass \\
    python3 tools/sign_android_release.py --apk out/momo.apk --out out/momo-signed.apk
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYSTORE_ENV = "MOMO_KEYSTORE"
PASSWORD_ENV = "MOMO_KEYSTORE_PASSWORD_FILE"
ALIAS_ENV = "MOMO_KEYSTORE_ALIAS"
DEFAULT_ALIAS = "momo-release"


class SigningUnavailable(RuntimeError):
    """Raised when the release cannot be signed under the rules above."""


def _resolve(name: str) -> Path:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SigningUnavailable(f"{name} is not set; refusing to sign without it")
    path = Path(value).expanduser()
    if not path.is_file():
        raise SigningUnavailable(f"{name} points at {path}, which is not a file")
    return path


def _inside_repository(path: Path) -> bool:
    try:
        path.resolve().relative_to(ROOT.resolve())
    except ValueError:
        return False
    return True


def check_keystore() -> tuple[Path, Path, str]:
    """Return the keystore, the password file and the alias, or refuse."""
    keystore = _resolve(KEYSTORE_ENV)
    if _inside_repository(keystore):
        raise SigningUnavailable(
            "the keystore is inside the repository; a release key never lives in the tree"
        )
    password = _resolve(PASSWORD_ENV)
    if _inside_repository(password):
        raise SigningUnavailable(
            "the password file is inside the repository; the vault writes it outside the tree"
        )
    mode = password.stat().st_mode & 0o777
    if mode & 0o077:
        raise SigningUnavailable(f"the password file is {mode:o}; it must be 0600")
    alias = os.environ.get(ALIAS_ENV, "").strip() or DEFAULT_ALIAS
    return keystore, password, alias


def _keytool() -> str:
    binary = shutil.which("keytool")
    if binary is None:
        raise SigningUnavailable("keytool is not installed; install a JDK to sign releases")
    return binary


def certificate_fingerprint(keystore: Path, password: Path, alias: str) -> str:
    """Open the keystore with the password and return the certificate fingerprint."""
    result = subprocess.run(  # noqa: S603 - fixed binary, typed arguments
        [_keytool(), "-list", "-v", "-keystore", str(keystore), "-storetype", "PKCS12",
         "-alias", alias, "-storepass:file", str(password)],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise SigningUnavailable(
            "the keystore did not open with the supplied password - "
            + (result.stderr.strip().splitlines() or ["no detail"])[-1]
        )
    for line in result.stdout.splitlines():
        if "SHA256:" in line:
            return line.strip().split("SHA256:", 1)[1].strip()
    raise SigningUnavailable("the keystore opened but carries no SHA256 fingerprint")


def sign(apk: Path, out: Path, keystore: Path, password: Path, alias: str) -> None:
    binary = shutil.which("apksigner")
    if binary is None:
        raise SigningUnavailable("apksigner is not installed; install the Android build tools")
    if not apk.is_file():
        raise SigningUnavailable(f"no such artifact: {apk}")
    result = subprocess.run(  # noqa: S603 - fixed binary, typed arguments
        [binary, "sign", "--ks", str(keystore), "--ks-type", "PKCS12", "--ks-key-alias", alias,
         "--ks-pass", f"file:{password}", "--out", str(out), str(apk)],
        capture_output=True, text=True, timeout=900,
    )
    if result.returncode != 0:
        raise SigningUnavailable(
            "apksigner refused: " + (result.stderr.strip().splitlines() or ["no detail"])[-1]
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apk", type=Path, help="artifact to sign")
    parser.add_argument("--out", type=Path, help="where to write the signed artifact")
    parser.add_argument("--fingerprint-only", action="store_true",
                        help="only prove the keystore opens and print its fingerprint")
    args = parser.parse_args(argv)
    try:
        keystore, password, alias = check_keystore()
        fingerprint = certificate_fingerprint(keystore, password, alias)
        print(f"keystore: {keystore.name} alias: {alias}")
        print(f"certificate sha256: {fingerprint}")
        if args.fingerprint_only:
            return 0
        if not args.apk or not args.out:
            raise SigningUnavailable("--apk and --out are required unless --fingerprint-only is set")
        sign(args.apk, args.out, keystore, password, alias)
        print(f"signed: {args.out}")
    except SigningUnavailable as error:
        print(f"sign_android_release: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
