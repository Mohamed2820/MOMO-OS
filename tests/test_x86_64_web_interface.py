"""The x86_64 image's web interface: the launcher's pixel path and its pins.

``board/momo/x86_64/web/momoweb.py`` runs inside the guest, so its two risky
steps are tested here on their own: decoding what ``xwd`` wrote, and copying
that into a framebuffer without guessing the layout. The package list is
checked too, because a pin without a hash is a download the build cannot
verify.
"""
from __future__ import annotations

import importlib.util
import json
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "board" / "momo" / "x86_64" / "web" / "momoweb.py"
PINS = ROOT / "board" / "momo" / "x86_64" / "web_packages.json"


def load_launcher():
    """Import momoweb.py by path: it is installed into the image, not a package."""
    spec = importlib.util.spec_from_file_location("momoweb", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    sys.modules["momoweb"] = module
    spec.loader.exec_module(module)
    return module


momoweb = load_launcher()


def xwd_dump(width: int = 4, height: int = 2, bits: int = 32, byte_order: int = 0,
             masks: tuple[int, int, int] = (0xFF0000, 0xFF00, 0xFF), fill: int = 0x11) -> bytes:
    """A minimal ZPixmap dump: 100-byte header, no colours, then the pixels."""
    stride = width * bits // 8
    header = struct.pack(
        "<25I", 100, 7, 2, 24, width, height, 0, byte_order, 32, 0, 32, bits,
        stride, 4, masks[0], masks[1], masks[2], 8, 0, 0, width, height, 0, 0, 0,
    )
    return header + bytes([fill]) * (stride * height)


def test_a_dump_decodes_to_the_geometry_it_reports() -> None:
    frame = momoweb.parse_xwd(xwd_dump(width=4, height=2))
    assert (frame.width, frame.height, frame.stride) == (4, 2, 16)
    assert frame.offset == 100
    assert len(frame.pixels) == 32


def test_a_bgrx_dump_copies_straight_into_the_framebuffer() -> None:
    assert momoweb.parse_xwd(xwd_dump()).copies_straight


def test_a_dump_in_another_layout_is_refused_not_misread() -> None:
    swapped = momoweb.parse_xwd(xwd_dump(masks=(0xFF, 0xFF00, 0xFF0000)))
    assert not swapped.copies_straight


def test_a_short_dump_is_an_error() -> None:
    with pytest.raises(momoweb.WebError):
        momoweb.parse_xwd(b"\x00" * 40)


def test_a_dump_with_a_version_this_reader_does_not_know_is_an_error() -> None:
    broken = bytearray(xwd_dump())
    struct.pack_into("<I", broken, 4, 6)
    with pytest.raises(momoweb.WebError):
        momoweb.parse_xwd(bytes(broken))


def test_blit_puts_the_frame_on_the_framebuffer_row_by_row(tmp_path: Path) -> None:
    path = tmp_path / "fb.bin"
    fd, geometry = momoweb.open_framebuffer(str(path), width=4, height=2)
    try:
        assert (geometry.width, geometry.height, geometry.stride) == (4, 2, 16)
        rows = momoweb.blit(fd, geometry, momoweb.parse_xwd(xwd_dump(fill=0x2A)))
    finally:
        import os

        os.close(fd)
    written = path.read_bytes()
    assert rows == 2
    assert written == bytes([0x2A]) * 32


def test_blit_refuses_a_frame_of_the_wrong_size(tmp_path: Path) -> None:
    path = tmp_path / "fb.bin"
    fd, geometry = momoweb.open_framebuffer(str(path), width=4, height=2)
    try:
        with pytest.raises(momoweb.WebError):
            momoweb.blit(fd, geometry, momoweb.parse_xwd(xwd_dump(width=8, height=2)))
    finally:
        import os

        os.close(fd)


def test_blit_refuses_a_layout_it_would_copy_wrong(tmp_path: Path) -> None:
    path = tmp_path / "fb.bin"
    fd, geometry = momoweb.open_framebuffer(str(path), width=4, height=2)
    try:
        frame = momoweb.parse_xwd(xwd_dump(byte_order=1))
        with pytest.raises(momoweb.WebError):
            momoweb.blit(fd, geometry, frame)
    finally:
        import os

        os.close(fd)


def test_the_pinned_web_stack_is_complete_and_hashed() -> None:
    pins = json.loads(PINS.read_text(encoding="utf-8"))
    packages = pins["packages"]
    assert pins["count"] == len(packages)
    assert len(packages) > 100, "the web stack needs python3, WebKit, X and the fonts"
    names = [item["filename"] for item in packages]
    assert len(set(names)) == len(names), "two pins would write the same file"
    for item in packages:
        assert item["url"].startswith(("http://", "https://")), item
        assert item["url"].endswith(".deb"), item
        assert len(item["sha256"]) == 64, item
    assert any("webkit2gtk" in name for name in names)
    assert any(name.startswith("python3-cryptography") for name in names)
    assert any(name.startswith("xvfb") for name in names)


def load_build():
    """Import build_image.py by path: it is a script, not an installed module."""
    spec = importlib.util.spec_from_file_location(
        "build_image", ROOT / "board" / "momo" / "x86_64" / "build_image.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["build_image"] = module
    spec.loader.exec_module(module)
    return module


def test_the_build_reads_the_pins_in_the_shape_it_downloads() -> None:
    build = load_build()
    artifacts = build.load_web_pins()
    assert len(artifacts) == json.loads(PINS.read_text(encoding="utf-8"))["count"]
    for artifact in artifacts:
        assert set(artifact) >= {"filename", "url", "sha256"}


def test_the_loader_cache_is_written_from_the_modules_in_the_image(tmp_path: Path) -> None:
    """The cache names the modules that are really there, with guest paths."""
    build = load_build()
    directory = tmp_path / build.LOADER_DIR
    directory.mkdir(parents=True)
    for name in ("libpixbufloader-svg.so", "libpixbufloader-bmp.so"):
        (directory / name).write_bytes(b"")
    written = build.write_loader_cache(tmp_path)
    assert written == ["libpixbufloader-bmp.so", "libpixbufloader-svg.so"]
    cache = (tmp_path / build.LOADER_CACHE).read_text(encoding="utf-8")
    assert f'"/{build.LOADER_DIR}/libpixbufloader-svg.so"' in cache
    assert '"image/svg+xml"' in cache
    assert '"image/bmp"' in cache
    assert cache.startswith("# GdkPixbuf Image Loader Modules file")


def test_the_loader_cache_leaves_out_a_module_it_cannot_describe(tmp_path: Path) -> None:
    build = load_build()
    directory = tmp_path / build.LOADER_DIR
    directory.mkdir(parents=True)
    (directory / "libpixbufloader-unknown.so").write_bytes(b"")
    assert build.write_loader_cache(tmp_path) == []
    assert "unknown" not in (tmp_path / build.LOADER_CACHE).read_text(encoding="utf-8")


def test_an_image_without_loaders_gets_no_cache(tmp_path: Path) -> None:
    assert load_build().write_loader_cache(tmp_path) == []


def test_the_loader_metadata_matches_what_gdk_pixbuf_writes_itself() -> None:
    """Every entry is checked against a cache gdk-pixbuf generated on a real host.

    PNG has no module in this distribution: it is compiled into
    libgdk-pixbuf, so the cache does not list it and must not pretend to.
    """
    host_cache = Path("/usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders.cache")
    if not host_cache.is_file():
        pytest.skip("no gdk-pixbuf cache on this host to compare against")
    blocks: dict[str, list[str]] = {}
    for raw in host_cache.read_text(encoding="utf-8").split("\n\n"):
        lines = [line for line in raw.splitlines() if line.strip()]
        if not lines or not lines[0].startswith('"/'):
            continue
        blocks[lines[0].rsplit("/", 1)[-1].rstrip('"')] = lines[1:]
    build = load_build()
    compared = 0
    for name, meta in build.LOADER_META.items():
        if name not in blocks:
            continue
        assert tuple(blocks[name]) == meta, f"{name} does not match gdk-pixbuf's own entry"
        compared += 1
    assert compared >= 8, "the comparison found almost nothing to check"
    assert "libpixbufloader-png.so" not in build.LOADER_META


def test_the_image_carries_the_tools_the_boot_needs() -> None:
    """ifconfig brings loopback up; without it the server binds and is refused."""
    build = load_build()
    for applet in ("insmod", "poweroff", "ifconfig"):
        assert applet in build.APPLETS


def test_the_runner_records_the_shell_s_api_screen() -> None:
    """The proof that the API answers is a screenshot of the shell, not a log."""
    runner = (ROOT / "board" / "momo" / "x86_64" / "run_qemu.py").read_text(encoding="utf-8")
    assert '"5", "momoui: screen=api", "07-api-status"' in runner
    assert '"api_status"' in runner


def test_the_browser_screen_is_opt_in() -> None:
    """WebKit aborts under this emulator, so a default run must not depend on it."""
    runner = (ROOT / "board" / "momo" / "x86_64" / "run_qemu.py").read_text(encoding="utf-8")
    assert '"--web"' in runner
    assert "--no-web" not in runner
