# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The x86_64 boot image target: pins, overlay, shell sources and the runner.

These tests never boot anything: the QEMU run is recorded in
``docs/evidence/x86_64-boot-2026-12-26/`` and the runner is exercised by hand
with ``python3 board/momo/x86_64/run_qemu.py``. What is checked here is that
the parts that would make an image wrong are still right.

They are plain ``unittest`` cases because the repository's validation job runs
``python3 -m unittest discover -s tests`` and installs nothing else.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "board/momo/x86_64"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    if spec.loader is None:
        raise AssertionError(f"cannot load {path}")
    spec.loader.exec_module(module)
    return module


class ImageTargetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.builder = load("momo_x86_64_build", TARGET / "build_image.py")
        cls.runner = load("momo_x86_64_run", TARGET / "run_qemu.py")
        cls.pins = json.loads((TARGET / "pins.json").read_text(encoding="utf-8"))

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(prefix="momo-x86_64-test-")
        self.addCleanup(self._temporary.cleanup)
        self.tmp = Path(self._temporary.name)

    def test_pins_cover_every_input_the_build_reads(self):
        names = [artifact["name"] for artifact in self.pins["artifacts"]]
        self.assertEqual(names, ["kernel", "modules", "busybox", "base"])
        kernel = [artifact for artifact in self.pins["artifacts"] if artifact["name"] == "kernel"][0]
        self.assertIn(self.pins["kernel_release"], kernel["filename"])

    def test_every_pin_is_hashed_and_fetched_over_https(self):
        for artifact in self.pins["artifacts"]:
            with self.subTest(artifact=artifact["name"]):
                self.assertTrue(artifact["url"].startswith("https://"), artifact["name"])
                self.assertEqual(len(artifact["sha256"]), 64, artifact["name"])
                self.assertTrue(artifact["url"].endswith(artifact["filename"]), artifact["name"])

    def test_kernel_command_line_boots_the_momo_init(self):
        self.assertIn("init=/sbin/momo-init", self.builder.KERNEL_CMDLINE)
        self.assertIn("root=/dev/sda", self.builder.KERNEL_CMDLINE)

    def test_overlay_scripts_are_executable(self):
        for relative in ("etc/init.d/S99momo", "usr/bin/momoctl"):
            path = TARGET / "rootfs" / relative
            self.assertTrue(path.is_file(), relative)
            self.assertTrue(path.stat().st_mode & 0o111, f"{relative} is not executable")
        init = TARGET / "init" / "momo-init"
        self.assertTrue(init.is_file())
        self.assertTrue(init.stat().st_mode & 0o111)

    def test_shell_scripts_parse(self):
        if shutil.which("sh") is None:
            self.skipTest("no POSIX shell to check with")
        for script in ("init/momo-init", "rootfs/etc/init.d/S99momo", "rootfs/usr/bin/momoctl"):
            with self.subTest(script=script):
                result = subprocess.run(["sh", "-n", str(TARGET / script)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_init_hands_the_console_to_the_shell_last(self):
        text = (TARGET / "init" / "momo-init").read_text(encoding="utf-8")
        lines = [line.strip() for line in text.splitlines()
                 if line.strip() and not line.strip().startswith("#")]
        self.assertEqual(lines[-1], "exec /usr/bin/momoui")
        self.assertIn("/etc/init.d/S99momo start", text)
        self.assertIn("modules.load", text)
        self.assertIn("vtconsole", text, "the kernel console would keep drawing over the shell")

    def test_modules_load_lists_what_the_builder_copies(self):
        listed = [line.strip() for line in
                  (TARGET / "rootfs/etc/momo/modules.load").read_text(encoding="utf-8").splitlines()
                  if line.strip() and not line.strip().startswith("#")]
        self.assertEqual(listed, [f"momo/{name}" for _, name in self.builder.MODULES])
        self.assertEqual(len(listed), len(set(listed)))

    def test_modules_load_in_dependency_order(self):
        order = [name for _, name in self.builder.MODULES]
        self.assertLess(order.index("drm.ko"), order.index("drm_kms_helper.ko"))
        self.assertLess(order.index("drm_kms_helper.ko"), order.index("virtio-gpu.ko"))
        self.assertLess(order.index("ttm.ko"), order.index("virtio-gpu.ko"))
        self.assertLess(order.index("cec.ko"), order.index("drm_kms_helper.ko"))

    def test_build_plan_lists_the_pinned_inputs(self):
        result = subprocess.run([str(TARGET / "build_image.py"), "--plan"],
                                capture_output=True, text=True, cwd=str(ROOT))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("kernel", result.stdout)
        self.assertIn("sha256=", result.stdout)

    def test_fetch_refuses_a_download_that_does_not_match_its_hash(self):
        source = self.tmp / "artifact.bin"
        source.write_bytes(b"not the pinned bytes")
        artifact = {"filename": "artifact.bin", "url": source.as_uri(), "sha256": "0" * 64}
        with self.assertRaises(self.builder.BuildError):
            self.builder.fetch(artifact, self.tmp / "cache")

    def test_offline_build_says_what_is_missing(self):
        artifact = {"filename": "missing.bin", "url": "https://example.invalid/missing.bin",
                    "sha256": "0" * 64}
        with self.assertRaisesRegex(self.builder.BuildError, "offline"):
            self.builder.fetch(artifact, self.tmp / "cache", offline=True)

    def test_runner_waits_for_one_marker_per_screen(self):
        markers = [marker for _, marker, _, _ in self.runner.SCREENS]
        self.assertEqual(len(markers), len(set(markers)))
        self.assertIn("momoui: MOMO UI READY", markers)
        for marker in markers:
            self.assertTrue(marker.startswith("momoui: "), marker)

    def test_runner_fails_a_run_with_a_kernel_panic(self):
        source = Path(self.runner.__file__).read_text(encoding="utf-8")
        self.assertIn("Kernel panic", source)
        self.assertIn('"crashed": crashed', source)

    def test_the_run_record_names_the_artifacts_it_booted(self):
        """A committed run record must not carry the builder's own directories."""
        image = Path("/build/x86_64/momo-x86_64.img")
        kernel = Path("/build/x86_64/vmlinuz")
        boot_log = Path("/build/x86_64/run/boot.log")
        binary = Path("/opt/qemu/bin/qemu-system-x86_64")
        bios = Path("/opt/qemu/share/qemu")
        monitor = Path("/tmp/momo-qemu-1234.sock")
        command = [str(binary), "-L", str(bios), "-kernel", str(kernel),
                   "-drive", f"file={image},format=raw,if=ide",
                   "-serial", f"file:{boot_log}",
                   "-monitor", f"unix:{monitor},server,nowait"]
        recorded = self.runner.recorded_command(command, binary=binary, bios=bios, image=image,
                                                kernel=kernel, boot_log=boot_log, monitor=monitor)
        for absolute in ("/build/", "/opt/", "/tmp/momo-qemu"):
            self.assertNotIn(absolute, recorded)
        self.assertIn("file=momo-x86_64.img,format=raw", recorded)
        self.assertIn("file:boot.log", recorded)
        self.assertIn("<monitor-socket>", recorded)

    def test_atlas_renders_every_string(self):
        try:
            from PIL import Image, features  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is not installed")
        if not features.check("raqm"):
            self.skipTest("Pillow was built without Raqm, so Arabic would not join")
        module = load("momo_render_strings", TARGET / "ui" / "render_strings.py")
        manifest = module.build(self.tmp)
        self.assertEqual(set(manifest["boxes"]), set(module.STRINGS))
        for key, box in manifest["boxes"].items():
            self.assertGreater(box["w"], 0, key)
            self.assertGreater(box["h"], 0, key)
        self.assertEqual((self.tmp / "atlas.bin").stat().st_size,
                         manifest["atlas_width"] * manifest["atlas_height"])
        header = (self.tmp / "atlas.h").read_text(encoding="utf-8")
        self.assertIn("momo_texts", header)
        self.assertIn("momo_glyphs", header)


if __name__ == "__main__":
    unittest.main()
