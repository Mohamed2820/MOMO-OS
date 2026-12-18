# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Mail accounts on this device: the address, the server, and the password.

The account list is a small file the person owns, and each password lives in the
same private area the model key uses: a 0600 file inside a 0700 directory, never
echoed back through the interface, never written to a log.

The app talks to a mail server only when the person asks it to, over TLS, with a
timeout and a byte cap. Nothing here connects on its own.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from intelligence.mail.secrets import SecretBox, SecretError, default_provider
from intelligence.ui.apps import AppError

ACCOUNTS_NAME = "accounts.json"
SECRETS_DIR = "secrets"
MAIL_SECRETS = "mail"
DIR_MODE = 0o700
FILE_MODE = 0o600
MAX_ACCOUNTS = 10
MAX_FIELD = 200
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,200}$")


class MailError(AppError):
    """Raised when an account cannot be stored or read as it must be."""


@dataclass(frozen=True)
class Account:
    """One mail account, as the interface may describe it."""

    id: str
    address: str
    host: str
    port: int
    username: str
    password_present: bool

    def as_json(self) -> dict[str, object]:
        return {"id": self.id, "address": self.address, "host": self.host,
                "port": self.port, "username": self.username,
                "password_present": self.password_present}


class MailStore:
    """Accounts and their passwords, kept apart on purpose."""

    def __init__(self, root: Path | None = None, platform_source=None,
                 box: SecretBox | None = None) -> None:
        self.root = Path(root or Path.home() / ".momo" / "mail").expanduser()
        self._private(self.root, DIR_MODE)
        self.box = box or SecretBox(default_provider(self.root / SECRETS_DIR / MAIL_SECRETS,
                                                     platform_source))

    def accounts(self) -> list[Account]:
        entries = self._read()
        return [self._account(entry) for entry in entries]

    def add(self, *, address: str, host: str, port: int, username: str,
            password: str) -> Account:
        email = (address or "").strip().lower()
        if not _EMAIL.match(email) or len(email) > MAX_FIELD:
            raise MailError("that is not an email address")
        server = (host or "").strip()
        if not _HOST.match(server):
            raise MailError("that is not a mail server name")
        if not isinstance(port, int) or not 1 <= port <= 65535:
            raise MailError("that is not a port")
        user = (username or email).strip()
        if len(user) > MAX_FIELD:
            raise MailError("that user name is too long")
        secret = (password or "").strip()
        if not secret:
            raise MailError("the password is empty")
        if len(secret) > MAX_FIELD * 4:
            raise MailError("that password is too long")
        entries = self._read()
        if any(entry.get("address") == email for entry in entries):
            raise MailError("this account is already added")
        if len(entries) >= MAX_ACCOUNTS:
            raise MailError("too many accounts on this device")
        identifier = f"acct-{len(entries) + 1}-{email.split('@')[0][:16]}"
        self._write_secret(identifier, secret)
        entries.append({"id": identifier, "address": email, "host": server,
                        "port": port, "username": user})
        self._write(entries)
        return self._account(entries[-1])

    def remove(self, account_id: str) -> None:
        entries = self._read()
        kept = [entry for entry in entries if entry.get("id") != account_id]
        if len(kept) == len(entries):
            raise MailError("no such account")
        try:
            self._secret_path(account_id).unlink()
        except FileNotFoundError:
            pass
        except OSError as error:
            raise MailError("the password could not be removed") from error
        self._write(kept)

    def password(self, account_id: str) -> str:
        """The password for one account, for a connection the person asked for.

        A file written before sealing existed is read once and sealed on the way
        out, so a plaintext password does not survive the next read.
        """
        path = self._secret_path(account_id)
        try:
            raw = path.read_bytes()
        except FileNotFoundError as error:
            raise MailError("that account has no password stored") from error
        except OSError as error:
            raise MailError("the password could not be read") from error
        try:
            secret = self.box.open(raw)
        except SecretError as error:
            raise MailError("the password could not be opened") from error
        if not raw.startswith(b"{"):
            self._write_secret(account_id, secret)
        return secret

    def get(self, account_id: str) -> Account:
        for account in self.accounts():
            if account.id == account_id:
                return account
        raise MailError("no such account")

    def _account(self, entry: dict) -> Account:
        identifier = str(entry.get("id") or "")
        return Account(id=identifier, address=str(entry.get("address") or ""),
                       host=str(entry.get("host") or ""), port=int(entry.get("port") or 993),
                       username=str(entry.get("username") or ""),
                       password_present=self._secret_path(identifier).is_file())

    def _secret_path(self, account_id: str) -> Path:
        if not account_id or "/" in account_id or ".." in account_id:
            raise MailError("that account id is not one of ours")
        return self.root / SECRETS_DIR / MAIL_SECRETS / f"{account_id}.key"

    def _write_secret(self, account_id: str, secret: str) -> None:
        directory = self.root / SECRETS_DIR / MAIL_SECRETS
        self._private(directory, DIR_MODE)
        path = self._secret_path(account_id)
        temporary = path.with_name(path.name + ".new")
        try:
            sealed = self.box.seal(secret)
        except SecretError as error:
            raise MailError("the password could not be sealed for this device") from error
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, sealed)
            finally:
                os.close(descriptor)
            os.replace(temporary, path)
        except OSError as error:
            raise MailError("the password could not be stored") from error
        self._private(path, FILE_MODE)

    def _read(self) -> list[dict]:
        path = self.root / ACCOUNTS_NAME
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except OSError as error:
            raise MailError("the accounts could not be read") from error
        try:
            parsed = json.loads(raw)
        except ValueError:
            return []
        return [entry for entry in parsed if isinstance(entry, dict)] if isinstance(parsed, list) else []

    def _write(self, entries: list[dict]) -> None:
        path = self.root / ACCOUNTS_NAME
        temporary = path.with_name(path.name + ".new")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
            try:
                os.write(descriptor, json.dumps(entries, ensure_ascii=False).encode("utf-8"))
            finally:
                os.close(descriptor)
            os.replace(temporary, path)
        except OSError as error:
            raise MailError("the accounts could not be saved") from error
        self._private(path, FILE_MODE)

    @staticmethod
    def _private(path: Path, mode: int) -> None:
        try:
            if mode == DIR_MODE:
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(path, mode)
            mode_now = path.stat().st_mode & 0o777
        except OSError as error:
            raise MailError(f"{path.name} cannot be made private") from error
        if mode_now & 0o077:
            raise MailError(f"{path.name} is readable by other users")


__all__ = ["ACCOUNTS_NAME", "Account", "MailError", "MailStore", "MAX_ACCOUNTS"]
