# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Decide whether an outbound request may leave this device, and to where.

The browser is the first component that needs the network, so the rule lives in
one place every caller shares: the interface, the AI layer, and anything added
later. A URL is allowed only when all of the following hold:

- the scheme is ``http`` or ``https`` (no ``file``, ``data``, ``ftp``, ``ws``);
- the host resolves, and **every** address it resolves to is public: loopback,
  private ranges, link-local, carrier-grade NAT, multicast, reserved and
  unspecified addresses are all refused, because a page that can reach
  ``127.0.0.1`` or ``192.168.*`` can reach services on this device and on the
  network it sits on;
- the port is one of the ordinary web ports unless the caller was explicitly
  given another;
- a redirect is re-checked with the same rules, so a public host cannot bounce
  the request into a private one.

Resolution is the part that matters: a name can resolve to several addresses,
and allowing the request because one of them is public is how a guard like this
gets bypassed.
"""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

ALLOWED_SCHEMES = ("http", "https")
DEFAULT_PORTS = (80, 443)
MAX_URL_LENGTH = 2048


class NetworkRefused(RuntimeError):
    """Raised when a request may not leave this device."""


@dataclass(frozen=True)
class Target:
    url: str
    scheme: str
    host: str
    port: int
    addresses: tuple[str, ...]


def _is_public(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    if parsed.is_private or parsed.is_loopback or parsed.is_link_local:
        return False
    if parsed.is_multicast or parsed.is_reserved or parsed.is_unspecified:
        return False
    return parsed.is_global


def resolve(host: str, resolver=socket.getaddrinfo) -> tuple[str, ...]:
    """Every address a host resolves to, or a refusal."""
    try:
        infos = resolver(host, None)
    except (OSError, UnicodeError) as error:
        raise NetworkRefused(f"the host {host!r} does not resolve") from error
    addresses = tuple(dict.fromkeys(info[4][0] for info in infos))
    if not addresses:
        raise NetworkRefused(f"the host {host!r} resolves to nothing")
    return addresses


def check(url: str, *, allow_other_ports: bool = False, resolver=socket.getaddrinfo) -> Target:
    """Return the resolved target, or raise with the reason it is refused."""
    if not url or len(url) > MAX_URL_LENGTH:
        raise NetworkRefused("the address is empty or too long")
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise NetworkRefused(f"only http and https are allowed, not {scheme or 'that'}")
    host = (parts.hostname or "").strip(".")
    if not host:
        raise NetworkRefused("the address names no host")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as error:
        raise NetworkRefused("the port is not a number") from error
    if not allow_other_ports and port not in DEFAULT_PORTS:
        raise NetworkRefused(f"port {port} is not a web port")
    addresses = resolve(host, resolver=resolver)
    refused = [address for address in addresses if not _is_public(address)]
    if refused:
        raise NetworkRefused(
            "the host resolves to a private or local address: " + ", ".join(sorted(refused))
        )
    return Target(url=url, scheme=scheme, host=host, port=port, addresses=addresses)


def check_redirect(original: str, location: str, *, resolver=socket.getaddrinfo) -> Target:
    """A redirect is a new request: it gets the same checks as the first one."""
    from urllib.parse import urljoin

    return check(urljoin(original, location), resolver=resolver)


__all__ = ["ALLOWED_SCHEMES", "NetworkRefused", "Target", "check", "check_redirect", "resolve"]
