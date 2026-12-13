import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "intelligence/security"
TARGET = ROOT / "board/momo/rootfs-overlay/usr/lib/momo/intelligence/security"
SYNC = ROOT / "tools/sync_overlay.py"


class SecurityOverlayGenerationTests(unittest.TestCase):
    def test_sync_generates_the_security_modules(self):
        written = subprocess.run(
            [sys.executable, str(SYNC), "--write"],
            cwd=ROOT, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(written.returncode, 0, written.stderr)
        for name in ("__init__.py", "linux_peercred.py", "ipc_protocol.py"):
            with self.subTest(module=name):
                self.assertEqual(
                    (SOURCE / name).read_text(encoding="utf-8"),
                    (TARGET / name).read_text(encoding="utf-8"),
                )


if __name__ == "__main__":
    unittest.main()
