# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Serve the MOMO interface on loopback: ``python3 -m intelligence.ui``.

The port defaults to 0, so the operating system picks a free one and the URL is
printed. Nothing is exposed beyond 127.0.0.1, and there is no flag to change
that: the interface is for the person holding the device.
"""
from __future__ import annotations

import argparse
import sys

from intelligence.autonomy.providers import load_model_settings
from intelligence.execution.cgroups import detect
from intelligence.ui.server import UiServer, build_state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0,
                        help="port to bind on 127.0.0.1; 0 lets the system choose")
    args = parser.parse_args(argv)

    settings = load_model_settings()
    backend, detail = detect()
    state = build_state(
        provider=settings.provider,
        model=settings.model,
        sandbox={"cgroup_backend": backend.kind if backend else None, "detail": detail},
    )
    with UiServer(port=args.port, state=state) as server:
        print(f"MOMO UI: {server.url}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
