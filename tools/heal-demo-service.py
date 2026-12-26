#!/usr/bin/env python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""A tiny real service used by the healing demo.

It reads its state file on start and on every request. If the file cannot be
parsed it prints the real traceback and exits non-zero, which is exactly the
kind of failure the loop is meant to find in a log and repair.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


def load_config(state_dir: str) -> dict:
    return json.loads(Path(state_dir, "config.json").read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    try:
        load_config(args.state)
    except Exception:
        traceback.print_exc()
        print("demo-web: refusing to start with an unreadable state file", file=sys.stderr)
        return 1

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib naming
            if self.path.split("?")[0] != "/healthz":
                self.send_response(404)
                self.end_headers()
                return
            try:
                config = load_config(args.state)
            except Exception:
                traceback.print_exc()
                sys.stderr.flush()
                os._exit(1)
            body = json.dumps({"ok": True, "greeting": config.get("greeting", "")}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *rest) -> None:
            sys.stderr.write("demo-web: " + fmt % rest + "\n")

    server = HTTPServer(("127.0.0.1", args.port), Handler)
    print(f"demo-web: listening on 127.0.0.1:{args.port}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
