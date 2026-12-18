# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The browser application: one address, one page, no automatic loading.

A navigation happens only because the person typed an address and pressed go.
The intelligence layer cannot navigate or download on its own: it has no path
into this module that skips the same call the interface makes, and every call
goes through the network policy first.

History stays in this process, in memory, bounded, and is never written to disk.
Downloads are not implemented here at all: when they arrive they go to the
isolated file area and nothing that arrives is ever executed.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from intelligence.net.fetch import FetchRefused, Page, fetch
from intelligence.net.policy import NetworkRefused

MAX_HISTORY = 50


@dataclass(frozen=True)
class Visit:
    url: str
    title: str
    ok: bool
    reason: str = ""

    def as_json(self) -> dict[str, object]:
        return {"url": self.url, "title": self.title, "ok": self.ok, "reason": self.reason}


class Browser:
    """One reader surface with a bounded, local-only history."""

    def __init__(self, max_history: int = MAX_HISTORY, fetcher=fetch) -> None:
        self._history: deque[Visit] = deque(maxlen=max_history)
        self._fetcher = fetcher

    @property
    def history(self) -> list[Visit]:
        return list(reversed(self._history))

    def navigate(self, url: str) -> Page:
        """Fetch a page the person asked for, or refuse with the reason."""
        try:
            page = self._fetcher(url)
        except (FetchRefused, NetworkRefused) as error:
            self._history.append(Visit(url=url, title="", ok=False, reason=str(error)))
            raise FetchRefused(str(error)) from error
        self._history.append(Visit(url=page.url, title=page.title, ok=True))
        return page


__all__ = ["Browser", "MAX_HISTORY", "Visit"]
