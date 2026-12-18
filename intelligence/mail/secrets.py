# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Mail passwords at rest: sealed with a device key, never stored as text.

A password on disk is a password in every backup, every debug dump and every
copy of the folder. So it is not stored as text. It is sealed with AES-256-GCM
under a key that comes from the device:

- on Android the key comes from the platform keystore, supplied by the shell
  that hosts this runtime, so the key material never lives beside the data;
- on a host with no keystore, the key is a 0600 file in a 0700 directory, which
  keeps the ciphertext and the key apart from anyone but this user;
- when neither is available, storing is refused rather than falling back to
  plaintext.

The envelope is a small JSON object: version, algorithm, nonce and ciphertext.
A file that is not an envelope is treated as a legacy plaintext password: it is
read once and re-sealed on the next write.
"""
from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path

try:  # pragma: no cover - the import itself is the capability
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except ImportError:  # pragma: no cover - exercised only where the package is absent
    AESGCM = None  # type: ignore[assignment]

VERSION = 1
ALGORITHM = "AES-256-GCM"
KEY_BYTES = 32
NONCE_BYTES = 12
DIR_MODE = 0o700
FILE_MODE = 0o600
KEY_NAME = "device.key"


class SecretError(RuntimeError):
    """Raised when a secret cannot be sealed, opened or stored safely."""


@dataclass(frozen=True)
class Envelope:
    """One sealed secret, as it sits in a file."""

    nonce: bytes
    ciphertext: bytes

    def as_json(self) -> dict[str, object]:
        return {"v": VERSION, "alg": ALGORITHM,
                "nonce": base64.b64encode(self.nonce).decode("ascii"),
                "ct": base64.b64encode(self.ciphertext).decode("ascii")}

    def to_bytes(self) -> bytes:
        return json.dumps(self.as_json(), sort_keys=True).encode("utf-8")

    @classmethod
    def parse(cls, raw: bytes) -> Envelope | None:
        """The envelope in these bytes, or None when they are not one."""
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(parsed, dict) or parsed.get("v") != VERSION:
            return None
        if parsed.get("alg") != ALGORITHM:
            return None
        try:
            nonce = base64.b64decode(str(parsed.get("nonce") or ""), validate=True)
            ciphertext = base64.b64decode(str(parsed.get("ct") or ""), validate=True)
        except (ValueError, TypeError):
            return None
        if len(nonce) != NONCE_BYTES or not ciphertext:
            return None
        return cls(nonce=nonce, ciphertext=ciphertext)


class KeyProvider:
    """Where the sealing key comes from. One method, so it can be replaced."""

    name = "none"

    def key(self) -> bytes:
        raise SecretError("no device key is available")


class FileKeyProvider(KeyProvider):
    """A key file only this user can read, created once and kept apart."""

    name = "file"

    def __init__(self, directory: Path) -> None:
        self.path = Path(directory) / KEY_NAME

    def key(self) -> bytes:
        try:
            if self.path.is_file():
                material = self.path.read_bytes()
                if len(material) == KEY_BYTES:
                    return material
            self.path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(self.path.parent, DIR_MODE)
            material = os.urandom(KEY_BYTES)
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, material)
            finally:
                os.close(descriptor)
            os.chmod(self.path, FILE_MODE)
            return material
        except OSError as error:
            raise SecretError("the device key could not be prepared") from error


class PlatformKeyProvider(KeyProvider):
    """A key handed over by the platform keystore, when a shell provides one."""

    name = "platform"

    def __init__(self, source) -> None:
        self._source = source

    def key(self) -> bytes:
        material = self._source()
        if isinstance(material, str):
            material = material.encode("utf-8")
        if not isinstance(material, bytes) or len(material) < KEY_BYTES:
            raise SecretError("the platform keystore did not return a usable key")
        return material[:KEY_BYTES]


class SecretBox:
    """Seal and open secrets with AES-256-GCM under one device key."""

    def __init__(self, provider: KeyProvider) -> None:
        if AESGCM is None:
            raise SecretError("this runtime has no AES-GCM implementation")
        self.provider = provider
        self._key: bytes | None = None

    @property
    def kind(self) -> str:
        return self.provider.name

    def _aead(self) -> AESGCM:
        if self._key is None:
            self._key = self.provider.key()
        return AESGCM(self._key)

    def seal(self, secret: str) -> bytes:
        if not secret:
            raise SecretError("there is nothing to seal")
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = self._aead().encrypt(nonce, secret.encode("utf-8"), ALGORITHM.encode("ascii"))
        return Envelope(nonce=nonce, ciphertext=ciphertext).to_bytes()

    def open(self, raw: bytes) -> str:
        """The secret in these bytes, whether they are sealed or legacy plaintext."""
        envelope = Envelope.parse(raw)
        if envelope is None:
            text = raw.decode("utf-8", "replace").strip()
            if not text:
                raise SecretError("the stored secret is empty")
            return text
        try:
            plain = self._aead().decrypt(envelope.nonce, envelope.ciphertext,
                                         ALGORITHM.encode("ascii"))
        except Exception as error:  # noqa: BLE001 - the cipher raises its own type
            raise SecretError("the stored secret could not be opened") from error
        return plain.decode("utf-8", "replace")


def default_provider(root: Path, platform_source=None) -> KeyProvider:
    """The best key this device can offer, in the order that keeps it safest."""
    if platform_source is not None:
        return PlatformKeyProvider(platform_source)
    return FileKeyProvider(root)


__all__ = ["ALGORITHM", "Envelope", "FileKeyProvider", "KeyProvider", "PlatformKeyProvider",
           "SecretBox", "SecretError", "default_provider"]
