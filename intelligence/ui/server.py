"""Serve the MOMO interface on loopback, and nowhere else.

Why a local web UI rather than a native toolkit:

- it runs on the resources a mid-range phone has: one Python process, no
  framework build step, plain HTML and CSS;
- it can be built and tested here, today, with nothing but the standard library,
  so the interface is proven before an Android shell exists;
- Arabic RTL is native to HTML and CSS, and the same page serves the desktop
  and convergence view;
- the WebView shell that shows it on the phone is a thin layer added later, and
  the interface does not change when it arrives.

The server binds ``127.0.0.1`` only. It refuses any other address, so the
interface is never reachable from the network, and it sends a content security
policy that forbids inline script, inline style and any external origin.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ASSETS = Path(__file__).resolve().parent / "assets"
LOOPBACK = "127.0.0.1"
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
}
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


class UiUnavailable(RuntimeError):
    """Raised when the interface cannot be served under these rules."""


@dataclass
class UiState:
    """What the status panel is allowed to say about this host."""

    runtime: str = "idle"
    tool_execution: str = "disabled"
    provider: str = ""
    model: str = ""
    sandbox: dict[str, object] = field(default_factory=dict)

    def as_json(self) -> dict[str, object]:
        return {
            "runtime": self.runtime,
            "tool_execution": self.tool_execution,
            "provider": self.provider,
            "model": self.model,
            "sandbox": self.sandbox,
        }


class _Handler(BaseHTTPRequestHandler):
    server_version = "MOMOUi/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - stdlib signature
        # The interface logs nothing: a request line can carry user data.
        return

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib signature
        route = self.path.split("?", 1)[0]
        if route == "/api/status":
            payload = json.dumps(self.server.state.as_json(), ensure_ascii=False).encode("utf-8")
            self._send(HTTPStatus.OK, payload, CONTENT_TYPES[".json"])
            return
        if route == "/":
            route = "/index.html"
        name = Path(route).name
        target = ASSETS / name
        if not target.is_file() or target.parent != ASSETS:
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain; charset=utf-8")
            return
        content_type = CONTENT_TYPES.get(target.suffix, "application/octet-stream")
        self._send(HTTPStatus.OK, target.read_bytes(), content_type)


class UiServer:
    """One interface server, bound to loopback, started and stopped explicitly."""

    def __init__(self, host: str = LOOPBACK, port: int = 0,
                 state: UiState | None = None) -> None:
        if host != LOOPBACK:
            raise UiUnavailable(
                f"the interface binds {LOOPBACK} only; refusing to serve on {host!r}"
            )
        self.state = state or UiState()
        self._server = ThreadingHTTPServer((host, port), _Handler)
        self._server.state = self.state  # type: ignore[attr-defined]

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    @property
    def url(self) -> str:
        host, port = self.address
        return f"http://{host}:{port}/"

    def serve_forever(self) -> None:
        self._server.serve_forever()

    def shutdown(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> UiServer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.shutdown()


def build_state(provider: str = "", model: str = "", sandbox: dict[str, object] | None = None,
                runtime: str = "idle", tool_execution: str = "disabled") -> UiState:
    return UiState(runtime=runtime, tool_execution=tool_execution, provider=provider,
                   model=model, sandbox=sandbox or {})


__all__ = ["UiServer", "UiState", "UiUnavailable", "build_state"]
