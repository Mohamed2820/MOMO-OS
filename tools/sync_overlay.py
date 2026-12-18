#!/usr/bin/env python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Keep the Buildroot runtime mirror in sync with the Python source of truth.

The Buildroot overlay ships a copy of the MOMO runtime modules so the image can
import them from ``/usr/lib/momo``. This script is the single supported way to
refresh that copy.

    python3 tools/sync_overlay.py --write   # copy sources into the overlay
    python3 tools/sync_overlay.py --check   # fail if the overlay is stale (CI)
"""
from __future__ import annotations

import argparse
import filecmp
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "intelligence"
TARGET = ROOT / "board/momo/rootfs-overlay/usr/lib/momo/intelligence"

# Package directories mirrored into the image. Documentation and JSON contracts
# stay in the repository only.
MIRRORED_PACKAGES = ("execution", "runtime", "security")
PACKAGE_INIT = "__init__.py"


def _pairs() -> list[tuple[Path, Path]]:
    pairs: list[tuple[Path, Path]] = [(SOURCE / PACKAGE_INIT, TARGET / PACKAGE_INIT)]
    for package in MIRRORED_PACKAGES:
        pairs.append((SOURCE / package / PACKAGE_INIT, TARGET / package / PACKAGE_INIT))
        for source_file in sorted((SOURCE / package).glob("*.py")):
            if source_file.name == PACKAGE_INIT:
                continue
            pairs.append((source_file, TARGET / package / source_file.name))
    return pairs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="copy sources into the overlay")
    group.add_argument("--check", action="store_true", help="report drift without writing")
    args = parser.parse_args(argv)

    stale: list[str] = []
    for source, target in _pairs():
        if not source.is_file():
            print(f"missing source: {source.relative_to(ROOT)}", file=sys.stderr)
            return 2
        if args.write:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            continue
        if not target.is_file() or not filecmp.cmp(source, target, shallow=False):
            stale.append(str(target.relative_to(ROOT)))

    if args.check:
        if stale:
            print("Overlay runtime mirror is stale. Run: python3 tools/sync_overlay.py --write", file=sys.stderr)
            for item in stale:
                print(f"  - {item}", file=sys.stderr)
            return 1
        print("Overlay runtime mirror matches intelligence/.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
