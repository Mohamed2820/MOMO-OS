"""The x86_64 image's web interface: the launcher's pixel path and its pins.

``board/momo/x86_64/web/momoweb.py`` runs inside the guest, so its two risky
steps are tested here on their own: decoding what ``xwd`` wrote, and copying
that into a framebuffer without guessing the layout. The package list is
checked too, because a pin without a hash is a download the build cannot
verify.

These are plain ``unittest`` cases: the repository's validation job runs
``python3 -m unittest discover -s tests`` and installs nothing else.
"""
from __future__ import annotations

import importlib.util
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "board" / "momo" / "x86_64" / "web" / "momoweb.py"
PINS = ROOT / "board" / "momo" / "x86_64" / "web_packages.json"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    if spec.loader is None:
        raise AssertionError(f"cannot load {path}")
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


momoweb = load_module("momoweb", LAUNCHER)


def xwd_dump(width: int = 4, height: int = 2, bits: int = 32, byte_order: int = 0,
             masks: tuple[int, int, int] = (0xFF0000, 0xFF00, 0xFF), fill: int = 0x11) -> bytes:
    """A minimal ZPixmap dump: 100-byte header, no colours, then the pixels."""
    stride = width * bits // 8
    header = struct.pack(
        "<25I", 100, 7, 2, 24, width, height, 0, byte_order, 32, 0, 32, bits,
        stride, 4, masks[0], masks[1], masks[2], 8, 0, 0, width, height, 0, 0, 0,
    )
    return header + bytes([fill]) * (stride * height)


class XwdTests(unittest.TestCase):
    def test_a_dump_decodes_to_the_geometry_it_reports(self):
        frame = momoweb.parse_xwd(xwd_dump(width=4, height=2))
        self.assertEqual((frame.width, frame.height, frame.stride), (4, 2, 16))
        self.assertEqual(frame.offset, 100)
        self.assertEqual(len(frame.pixels), 32)

    def test_a_bgrx_dump_copies_straight_into_the_framebuffer(self):
        self.assertTrue(momoweb.parse_xwd(xwd_dump()).copies_straight)

    def test_a_dump_in_another_layout_is_refused_not_misread(self):
        swapped = momoweb.parse_xwd(xwd_dump(masks=(0xFF, 0xFF00, 0xFF0000)))
        self.assertFalse(swapped.copies_straight)

    def test_a_short_dump_is_an_error(self):
        with self.assertRaises(momoweb.WebError):
            momoweb.parse_xwd(b"\x00" * 40)

    def test_a_dump_with_a_version_this_reader_does_not_know_is_an_error(self):
        broken = bytearray(xwd_dump())
        struct.pack_into("<I", broken, 4, 6)
        with self.assertRaises(momoweb.WebError):
            momoweb.parse_xwd(bytes(broken))


class BlitTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(prefix="momo-web-test-")
        self.addCleanup(self._temporary.cleanup)
        self.tmp = Path(self._temporary.name)

    def _framebuffer(self):
        path = self.tmp / "fb.bin"
        fd, geometry = momoweb.open_framebuffer(str(path), width=4, height=2)
        self.addCleanup(os.close, fd)
        return path, fd, geometry

    def test_blit_puts_the_frame_on_the_framebuffer_row_by_row(self):
        path, fd, geometry = self._framebuffer()
        self.assertEqual((geometry.width, geometry.height, geometry.stride), (4, 2, 16))
        rows = momoweb.blit(fd, geometry, momoweb.parse_xwd(xwd_dump(fill=0x2A)))
        self.assertEqual(rows, 2)
        self.assertEqual(path.read_bytes(), bytes([0x2A]) * 32)

    def test_blit_refuses_a_frame_of_the_wrong_size(self):
        path, fd, geometry = self._framebuffer()
        with self.assertRaises(momoweb.WebError):
            momoweb.blit(fd, geometry, momoweb.parse_xwd(xwd_dump(width=8, height=2)))

    def test_blit_refuses_a_layout_it_would_copy_wrong(self):
        path, fd, geometry = self._framebuffer()
        frame = momoweb.parse_xwd(xwd_dump(byte_order=1))
        with self.assertRaises(momoweb.WebError):
            momoweb.blit(fd, geometry, frame)


class PinTests(unittest.TestCase):
    def test_the_pinned_web_stack_is_complete_and_hashed(self):
        pins = json.loads(PINS.read_text(encoding="utf-8"))
        packages = pins["packages"]
        self.assertEqual(pins["count"], len(packages))
        self.assertGreater(len(packages), 100,
                           "the web stack needs python3, WebKit, X and the fonts")
        names = [item["filename"] for item in packages]
        self.assertEqual(len(set(names)), len(names), "two pins would write the same file")
        for item in packages:
            self.assertTrue(item["url"].startswith("https://"), item)
            self.assertTrue(item["url"].endswith(".deb"), item)
            self.assertEqual(len(item["sha256"]), 64, item)
        self.assertTrue(any("webkit2gtk" in name for name in names))
        self.assertTrue(any(name.startswith("python3-cryptography") for name in names))
        self.assertTrue(any(name.startswith("xvfb") for name in names))

    def test_the_build_reads_the_pins_in_the_shape_it_downloads(self):
        build = load_module("build_image", ROOT / "board" / "momo" / "x86_64" / "build_image.py")
        artifacts = build.load_web_pins()
        self.assertEqual(len(artifacts), json.loads(PINS.read_text(encoding="utf-8"))["count"])
        for artifact in artifacts:
            self.assertGreaterEqual(set(artifact), {"filename", "url", "sha256"})


class LoaderCacheTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(prefix="momo-loader-test-")
        self.addCleanup(self._temporary.cleanup)
        self.tmp = Path(self._temporary.name)
        self.build = load_module("build_image", ROOT / "board" / "momo" / "x86_64" / "build_image.py")

    def test_the_loader_cache_is_written_from_the_modules_in_the_image(self):
        """The cache names the modules that are really there, with guest paths."""
        directory = self.tmp / self.build.LOADER_DIR
        directory.mkdir(parents=True)
        for name in ("libpixbufloader-svg.so", "libpixbufloader-bmp.so"):
            (directory / name).write_bytes(b"")
        written = self.build.write_loader_cache(self.tmp)
        self.assertEqual(written, ["libpixbufloader-bmp.so", "libpixbufloader-svg.so"])
        cache = (self.tmp / self.build.LOADER_CACHE).read_text(encoding="utf-8")
        self.assertIn(f'"/{self.build.LOADER_DIR}/libpixbufloader-svg.so"', cache)
        self.assertIn('"image/svg+xml"', cache)
        self.assertIn('"image/bmp"', cache)
        self.assertTrue(cache.startswith("# GdkPixbuf Image Loader Modules file"))

    def test_the_loader_cache_leaves_out_a_module_it_cannot_describe(self):
        directory = self.tmp / self.build.LOADER_DIR
        directory.mkdir(parents=True)
        (directory / "libpixbufloader-unknown.so").write_bytes(b"")
        self.assertEqual(self.build.write_loader_cache(self.tmp), [])
        self.assertNotIn("unknown", (self.tmp / self.build.LOADER_CACHE).read_text(encoding="utf-8"))

    def test_an_image_without_loaders_gets_no_cache(self):
        self.assertEqual(self.build.write_loader_cache(self.tmp), [])

    def test_the_loader_metadata_matches_what_gdk_pixbuf_writes_itself(self):
        """Every entry is checked against a cache gdk-pixbuf generated on a real host.

        PNG has no module in this distribution: it is compiled into
        libgdk-pixbuf, so the cache does not list it and must not pretend to.
        """
        host_cache = Path("/usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders.cache")
        if not host_cache.is_file():
            self.skipTest("no gdk-pixbuf cache on this host to compare against")
        blocks: dict[str, list[str]] = {}
        for raw in host_cache.read_text(encoding="utf-8").split("\n\n"):
            lines = [line for line in raw.splitlines() if line.strip()]
            if not lines or not lines[0].startswith('"/'):
                continue
            blocks[lines[0].rsplit("/", 1)[-1].rstrip('"')] = lines[1:]
        compared = 0
        for name, meta in self.build.LOADER_META.items():
            if name not in blocks:
                continue
            self.assertEqual(tuple(blocks[name]), meta,
                             f"{name} does not match gdk-pixbuf's own entry")
            compared += 1
        self.assertGreaterEqual(compared, 8, "the comparison found almost nothing to check")
        self.assertNotIn("libpixbufloader-png.so", self.build.LOADER_META)

    def test_the_image_carries_the_tools_the_boot_needs(self):
        """ifconfig brings loopback up; without it the server binds and is refused."""
        for applet in ("insmod", "poweroff", "ifconfig"):
            self.assertIn(applet, self.build.APPLETS)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.runner = (ROOT / "board" / "momo" / "x86_64" / "run_qemu.py").read_text(encoding="utf-8")

    def test_the_runner_records_the_shell_s_api_screen(self):
        """The proof that the API answers is a screenshot of the shell, not a log."""
        self.assertIn('"5", "momoui: screen=api", "07-api-status"', self.runner)
        self.assertIn('"api_status"', self.runner)

    def test_the_browser_screen_is_opt_in(self):
        """WebKit aborts under this emulator, so a default run must not depend on it."""
        self.assertIn('"--web"', self.runner)
        self.assertNotIn("--no-web", self.runner)

    def test_the_run_record_names_the_artifacts_it_booted(self):
        runner = load_module("run_qemu", ROOT / "board" / "momo" / "x86_64" / "run_qemu.py")
        image = Path("/build/momo-x86_64.img")
        kernel = Path("/build/vmlinuz")
        boot_log = Path("/build/run/boot.log")
        binary = Path("/opt/qemu/bin/qemu-system-x86_64")
        bios = Path("/opt/qemu/share/qemu")
        monitor = Path("/tmp/momo-qemu-1.sock")
        command = [str(binary), "-L", str(bios), "-kernel", str(kernel),
                   "-drive", f"file={image},format=raw,if=ide",
                   "-serial", f"file:{boot_log}", "-monitor", f"unix:{monitor},server"]
        recorded = runner.recorded_command(command, binary=binary, bios=bios, image=image,
                                           kernel=kernel, boot_log=boot_log, monitor=monitor)
        for absolute in ("/build/", "/opt/", "/tmp/momo-qemu"):
            self.assertNotIn(absolute, recorded)


if __name__ == "__main__":
    unittest.main()
