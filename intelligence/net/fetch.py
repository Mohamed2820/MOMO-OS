# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Fetch a page under the network policy, and reduce it to readable text.

Everything here is bounded: a URL is checked before it is opened, every redirect
is checked again, the response is capped in bytes, only textual content is
accepted, and nothing is executed. There is no cookie jar and no credentials, so
a fetch cannot carry a session from anywhere else.
"""
from __future__ import annotations

import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from html import unescape

from intelligence.net.policy import NetworkRefused, check, check_redirect

MAX_BYTES = 1_000_000
TIMEOUT_SECONDS = 10
TEXT_TYPES = ("text/html", "text/plain", "application/xhtml+xml")
USER_AGENT = "MOMO/1 (+local reader)"
SCRIPT_BLOCK = re.compile(r"(?is)<(script|style|noscript)\b.*?</\1>")
COMMENT = re.compile(r"(?s)<!--.*?-->")
TAG = re.compile(r"(?s)<[^>]+>")
TITLE = re.compile(r"(?is)<title[^>]*>(.*?)</title>")
SPACES = re.compile(r"[ \t\r\f\v]+")
BLANK_LINES = re.compile(r"\n{3,}")


class FetchRefused(RuntimeError):
    """Raised when a fetch may not happen, or its answer is unusable."""


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    text: str
    content_type: str
    truncated: bool


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Every hop is a new request and gets the same checks as the first."""

    max_repeats = 3
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 - stdlib signature
        try:
            check_redirect(req.full_url, newurl)
        except NetworkRefused as error:
            raise FetchRefused(str(error)) from error
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def strip_html(markup: str) -> str:
    """Reduce markup to readable text without executing or trusting anything."""
    without_scripts = SCRIPT_BLOCK.sub(" ", markup)
    without_comments = COMMENT.sub(" ", without_scripts)
    text = TAG.sub("\n", without_comments)
    text = unescape(text)
    lines = [SPACES.sub(" ", line).strip() for line in text.splitlines()]
    kept = [line for line in lines if line]
    return BLANK_LINES.sub("\n\n", "\n".join(kept)).strip()


def page_title(markup: str) -> str:
    found = TITLE.search(markup)
    if not found:
        return ""
    return SPACES.sub(" ", unescape(TAG.sub("", found.group(1)))).strip()[:200]


def fetch(url: str, *, timeout: float = TIMEOUT_SECONDS, max_bytes: int = MAX_BYTES,
          opener=None, resolver=socket.getaddrinfo) -> Page:
    """Fetch one page, or refuse."""
    try:
        check(url, resolver=resolver)
    except NetworkRefused as error:
        raise FetchRefused(str(error)) from error
    handlers = [_Redirects()]
    open_url = opener or urllib.request.build_opener(*handlers).open
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept": "text/html,text/plain"})
    try:
        response = open_url(request, timeout=timeout)
    except FetchRefused:
        raise
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise FetchRefused(f"the page could not be fetched: {error}") from error
    with response:
        content_type = (response.headers.get("Content-Type", "") or "").split(";")[0].strip().lower()
        if content_type and content_type not in TEXT_TYPES:
            raise FetchRefused(f"{content_type} is not a readable page type")
        raw = response.read(max_bytes + 1)
    truncated = len(raw) > max_bytes
    body = raw[:max_bytes].decode("utf-8", errors="replace")
    if content_type in ("text/html", "application/xhtml+xml", ""):
        title = page_title(body)
        text = strip_html(body)
    else:
        title = ""
        text = body.strip()
    return Page(url=url, title=title, text=text, content_type=content_type or "text/plain",
                truncated=truncated)


__all__ = ["FetchRefused", "MAX_BYTES", "Page", "fetch", "page_title", "strip_html"]
