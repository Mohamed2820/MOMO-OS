# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The mail application: the accounts, and one bounded inbox read per request.

Nothing here connects on its own. A fetch happens because the person pressed a
button, it uses the account they chose, and it returns headers only. The password
is read from the private store at the moment of the connection and is never part
of a result.
"""
from __future__ import annotations

from pathlib import Path

from intelligence.mail.imap import DEFAULT_LIMIT, ImapClient, MailConnectionError
from intelligence.mail.store import Account, MailError, MailStore


class MailService:
    """Accounts on this device, and a read that only the person can start."""

    def __init__(self, store: MailStore | None = None, client_factory=None,
                 imap_factory=None) -> None:
        self.store = store or MailStore()
        self._client_factory = client_factory
        self._imap_factory = imap_factory or ImapClient

    def accounts(self) -> list[Account]:
        return self.store.accounts()

    def add(self, **fields) -> Account:
        return self.store.add(**fields)

    def remove(self, account_id: str) -> list[Account]:
        self.store.remove(account_id)
        return self.store.accounts()

    def fetch(self, account_id: str, limit: int = DEFAULT_LIMIT) -> dict[str, object]:
        """Read the inbox of one account the person asked for."""
        account = self.store.get(account_id)
        password = self.store.password(account_id)
        client = self._imap_factory(account.host, account.port)
        if self._client_factory is not None:
            client = self._imap_factory(account.host, account.port, factory=self._client_factory)
        try:
            client.connect(account.username, password)
            messages = client.inbox(limit)
        finally:
            client.close()
        return {"account": account.address, "messages": [item.as_json() for item in messages]}


def default_service(root: Path | None = None) -> MailService:
    return MailService(store=MailStore(root))


__all__ = ["MailConnectionError", "MailError", "MailService", "default_service"]
