# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The settings application: the person's own choices, and their own key.

Two files, both private to this device and both outside the repository:

- ``settings.json`` holds what the person chose: the model provider, the model
  name, and the time zone. It is written with mode 0600.
- ``secrets/<provider>.key`` holds the provider's API key, also 0600, in a
  directory that only this user can enter.

The key is write-only from the interface's point of view: it goes in once, and
nothing here ever reads it back out. ``state()`` says whether a key is present
and how long it is, never what it is. A directory that cannot be made private
is a refusal, because a key on a world-readable path is not stored, it is
leaked.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from intelligence.autonomy.providers import DEFAULT_PROVIDER, PROFILES, active_profile
from intelligence.ui.apps import resolve_zone

ROOT_ENV = "MOMO_SETTINGS_ROOT"
DEFAULT_ROOT = Path.home() / ".momo"
SETTINGS_NAME = "settings.json"
SECRETS_DIR = "secrets"
MAX_KEY = 4096
MAX_MODEL = 128
DIR_MODE = 0o700
FILE_MODE = 0o600


class SettingsError(RuntimeError):
    """Raised when a setting cannot be stored the way it must be stored."""


@dataclass(frozen=True)
class Stored:
    """What is on disk, as the interface may describe it."""

    provider: str
    model: str
    zone: str
    key_present: bool

    def as_json(self) -> dict[str, object]:
        return {"provider": self.provider, "model": self.model, "zone": self.zone,
                "key_present": self.key_present}


class SettingsService:
    """The settings the person owns, and the key they brought."""

    def __init__(self, root: Path | None = None) -> None:
        chosen = root or Path(os.environ.get(ROOT_ENV, "") or DEFAULT_ROOT)
        self.root = Path(chosen).expanduser()
        self._private(self.root, DIR_MODE)

    def state(self) -> Stored:
        data = self._read()
        provider = str(data.get("provider") or DEFAULT_PROVIDER)
        return Stored(provider=provider, model=str(data.get("model") or ""),
                      zone=str(data.get("zone") or ""),
                      key_present=self._key_path(provider).is_file())

    def save(self, *, provider: str | None = None, model: str | None = None,
             zone: str | None = None, key: str | None = None) -> Stored:
        """Store a choice, and a key when one is given, and never echo it back."""
        data = self._read()
        if provider is not None:
            chosen = provider.strip().lower()
            try:
                active_profile(chosen)
            except ValueError as error:
                raise SettingsError(str(error)) from error
            data["provider"] = chosen
        if model is not None:
            name = model.strip()
            if len(name) > MAX_MODEL:
                raise SettingsError("that model name is too long")
            data["model"] = name
        if zone is not None:
            name = zone.strip()
            data["zone"] = str(resolve_zone(name))
        if key is not None:
            self._write_key(str(data.get("provider") or DEFAULT_PROVIDER), key)
        self._write(data)
        return self.state()

    def clear_key(self, provider: str | None = None) -> Stored:
        """Remove the stored key for a provider."""
        name = (provider or str(self._read().get("provider") or DEFAULT_PROVIDER)).lower()
        path = self._key_path(name)
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            raise SettingsError(f"the key could not be removed: {error}") from error
        return self.state()

    def _key_path(self, provider: str) -> Path:
        if provider not in PROFILES:
            raise SettingsError(f"unknown model provider {provider!r}")
        return self.root / SECRETS_DIR / f"{provider}.key"

    def _write_key(self, provider: str, key: str) -> None:
        value = (key or "").strip()
        if not value:
            raise SettingsError("the key is empty")
        if len(value) > MAX_KEY:
            raise SettingsError("that key is too long")
        if any(character.isspace() for character in value):
            raise SettingsError("a key with spaces is not a key")
        secrets_dir = self.root / SECRETS_DIR
        self._private(secrets_dir, DIR_MODE)
        path = self._key_path(provider)
        temporary = path.with_name(path.name + ".new")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, value.encode("utf-8"))
            finally:
                os.close(descriptor)
            os.replace(temporary, path)
        except OSError as error:
            raise SettingsError(f"the key could not be stored: {error}") from error
        self._private(path, FILE_MODE)

    def _read(self) -> dict[str, object]:
        path = self.root / SETTINGS_NAME
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as error:
            raise SettingsError(f"the settings could not be read: {error}") from error
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _write(self, data: dict[str, object]) -> None:
        path = self.root / SETTINGS_NAME
        temporary = path.with_name(path.name + ".new")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8"))
            finally:
                os.close(descriptor)
            os.replace(temporary, path)
        except OSError as error:
            raise SettingsError(f"the settings could not be saved: {error}") from error
        self._private(path, FILE_MODE)

    @staticmethod
    def _private(path: Path, mode: int) -> None:
        """Create or tighten a path, and refuse when it cannot be private."""
        try:
            if mode == DIR_MODE:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(path, mode)
            mode_now = path.stat().st_mode & 0o777
        except OSError as error:
            raise SettingsError(f"{path.name} cannot be made private: {error}") from error
        if mode_now & 0o077:
            raise SettingsError(f"{path.name} is readable by other users")


__all__ = ["DEFAULT_ROOT", "ROOT_ENV", "SettingsError", "SettingsService", "Stored"]
