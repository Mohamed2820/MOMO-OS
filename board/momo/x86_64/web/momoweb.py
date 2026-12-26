#!/usr/bin/python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Put the MOMO web interface on the framebuffer of the x86_64 image.

The native shell (``momoui``) draws its own screens with a bitmap atlas because
the image carries no font engine. The interface in ``intelligence/ui`` is a real
web application, so showing it needs a real browser engine: this launcher
starts the interface on loopback, opens it in WebKitGTK inside a virtual X
server, and copies what the X server holds onto ``/dev/fb0``.

Nothing here is a mock. Every step either works and says so on the console, or
fails and says why:

1. ``python3 -m intelligence.ui`` serves the interface on 127.0.0.1 only and
   prints the URL it bound.
2. ``Xvfb`` gives the browser a 720x1280 X server with no hardware behind it.
3. ``MiniBrowser`` (the WebKitGTK reference browser that ships with
   ``libwebkit2gtk-4.1-0``) loads that URL, runs the page's ES5 script and
   paints it.
4. ``xwd`` dumps the X server's root window and this process copies the pixels
   to the framebuffer, so the QEMU screendump shows what WebKit drew.

The markers on the console are the evidence, and they are checkable:

    momoweb: server url http://127.0.0.1:8080/
    momoweb: server status {...}          # the guest's own /api/status answer
    momoweb: webkit window "MOMO" 720x1280+0+0
    momoweb: framebuffer 720x1280 32bpp stride=2880
    momoweb: WEB READY frame=1 sha256=...

``run_qemu.py`` waits for ``momoweb: WEB READY`` before it takes the screenshot,
and the screenshot is the framebuffer, not the browser's own output.

Keys: ``1`` hands the screen back to the native shell, ``q`` powers the guest
off. The keys are read from the same evdev device ``momoui`` uses.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import mmap
import os
import select
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

PYTHON = "/usr/bin/python3"
UI_PACKAGE_PATH = "/usr/lib/momo"
BROWSER = "/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/MiniBrowser"
WINDOW_MANAGER = "/usr/bin/matchbox-window-manager"
XVFB = "/usr/bin/Xvfb"
XWD = "/usr/bin/xwd"
XWININFO = "/usr/bin/xwininfo"
NATIVE_SHELL = "/usr/bin/momoui"
POWEROFF = "/bin/poweroff"

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602

KEY_1 = 2
KEY_Q = 16

# The window title the browser takes from <title>MOMO</title>. Seeing it means
# WebKit parsed the page: nothing else in this image sets that title.
PAGE_TITLE = "MOMO"

# A 32bpp X TrueColor pixel is B,G,R,X in memory on a little-endian machine,
# which is exactly the layout virtio-gpu hands the framebuffer.
STRAIGHT_COPY_MASKS = (0xFF0000, 0xFF00, 0xFF)


def log(message: str) -> None:
    print(message, flush=True)


class WebError(RuntimeError):
    """A step that cannot be faked and did not work."""


@dataclass(frozen=True)
class Geometry:
    width: int
    height: int
    bits_per_pixel: int
    stride: int
    bytes: int


@dataclass(frozen=True)
class Frame:
    """One xwd dump, decoded far enough to know how to copy it."""

    width: int
    height: int
    stride: int
    bits_per_pixel: int
    byte_order: int
    masks: tuple[int, int, int]
    offset: int
    pixels: bytes

    @property
    def copies_straight(self) -> bool:
        return (self.bits_per_pixel == 32 and self.byte_order == 0
                and self.masks == STRAIGHT_COPY_MASKS)


def parse_xwd(data: bytes) -> Frame:
    """Decode the parts of the XWD format this launcher needs.

    XWD is a 100-byte header of 32-bit fields in the server's byte order, then
    ``ncolors`` colour entries, then the window name up to ``header_size``, then
    ``bytes_per_line * height`` bytes of pixels. Every field is read from the
    dump rather than assumed, so a server with a different visual is detected
    instead of silently copied wrong.
    """
    if len(data) < 100:
        raise WebError(f"xwd dump is {len(data)} bytes, shorter than its header")
    for order in ("<", ">"):
        header = struct.unpack_from(order + "25I", data, 0)
        if header[1] == 7:
            break
    else:
        raise WebError("xwd dump does not carry file_version 7")
    endian = "little" if order == "<" else "big"
    (header_size, _, _pixmap_format, _depth, width, height, _xoffset, byte_order, _unit, _bit_order,
     _pad, bits_per_pixel, bytes_per_line, _visual_class, red, green, blue, _bits_per_rgb,
     _colormap_entries, ncolors, *_rest) = header
    if header_size < 100 or header_size > len(data):
        raise WebError(f"xwd header_size {header_size} does not fit a {len(data)}-byte dump")
    if bits_per_pixel not in (24, 32):
        raise WebError(f"xwd reports {bits_per_pixel} bits per pixel; this launcher copies 32")
    offset = header_size + ncolors * 12
    needed = bytes_per_line * height
    if offset + needed > len(data):
        raise WebError(f"xwd pixels need {offset + needed} bytes, dump has {len(data)} ({endian}-endian header)")
    return Frame(
        width=width,
        height=height,
        stride=bytes_per_line,
        bits_per_pixel=bits_per_pixel,
        byte_order=byte_order,
        masks=(red, green, blue),
        offset=offset,
        pixels=data[offset:offset + needed],
    )


def read_framebuffer_geometry(fd: int) -> Geometry:
    variable = fcntl.ioctl(fd, FBIOGET_VSCREENINFO, bytes(160))
    width, height, virtual_width, _virtual_height, _xo, _yo, bits, _gray = struct.unpack_from("<8I", variable, 0)
    fixed = fcntl.ioctl(fd, FBIOGET_FSCREENINFO, bytes(128))
    line_length, _smem_len = struct.unpack_from("<II", fixed, 48)
    stride = line_length or virtual_width * (bits // 8)
    return Geometry(width=width, height=height, bits_per_pixel=bits, stride=stride,
                    bytes=stride * height)


def open_framebuffer(path: str, width: int, height: int) -> tuple[int, Geometry]:
    """Open the framebuffer, or a plain file that stands in for it in tests."""
    if path == "/dev/fb0":
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError as error:
            raise WebError(f"cannot open {path}: {error}") from error
        return fd, read_framebuffer_geometry(fd)
    geometry = Geometry(width=width, height=height, bits_per_pixel=32, stride=width * 4,
                        bytes=width * height * 4)
    handle = Path(path)
    if not handle.exists():
        handle.write_bytes(bytes(geometry.bytes))
    fd = os.open(path, os.O_RDWR)
    return fd, geometry


def blit(fd: int, geometry: Geometry, frame: Frame) -> int:
    """Copy one decoded X frame onto the framebuffer. Returns the rows copied."""
    if frame.width != geometry.width or frame.height != geometry.height:
        raise WebError(f"xwd is {frame.width}x{frame.height}, framebuffer is "
                       f"{geometry.width}x{geometry.height}")
    if geometry.bits_per_pixel not in (24, 32):
        raise WebError(f"framebuffer reports {geometry.bits_per_pixel} bits per pixel")
    if not frame.copies_straight:
        raise WebError(f"xwd pixels are not BGRX (order={frame.byte_order}, masks={frame.masks}); "
                       "refusing to copy them straight into the framebuffer")
    row_bytes = geometry.width * 4
    memory = mmap.mmap(fd, geometry.bytes, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    try:
        for row in range(geometry.height):
            source = row * frame.stride
            target = row * geometry.stride
            memory[target:target + row_bytes] = frame.pixels[source:source + row_bytes]
        memory.flush()
    finally:
        memory.close()
    return geometry.height


SIOCGIFFLAGS = 0x8913
SIOCSIFFLAGS = 0x8914
IFF_UP = 0x1


# A 1x1 PNG. The image has to be able to decode it: GTK aborts on its first
# icon if gdk-pixbuf cannot, so the launcher checks before it starts a browser
# and says what happened on the console.
PROBE_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
    "0000000c49444154789c63f8cfc0000003010100c9fe92ef0000000049454e44ae426082"
)
THUMBNAILER = "/usr/bin/gdk-pixbuf-thumbnailer"


def check_image_decoding(directory: Path) -> str:
    """Decode a PNG with gdk-pixbuf and describe the result.

    A failure here is the reason a browser would abort on its first icon, and
    it is worth one line on the console rather than a guess.
    """
    source = directory / "probe.png"
    target = directory / "probe-thumb.png"
    source.write_bytes(PROBE_PNG)
    if target.exists():
        target.unlink()
    if not Path(THUMBNAILER).is_file():
        return "skipped: no gdk-pixbuf thumbnailer in this image"
    result = subprocess.run(  # noqa: S603 - fixed helper, no caller data
        [THUMBNAILER, "-s", "16", str(source), str(target)],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode == 0 and target.is_file():
        return "ok"
    detail = (result.stderr or result.stdout).strip().splitlines()
    return f"failed: {detail[-1] if detail else 'no detail'}"


def bring_up_loopback(name: str = "lo") -> bool:
    """Bring the loopback interface up, because nothing else in this image does.

    The kernel has ``lo`` from boot, but an interface that is not up answers no
    connection: the server can bind 127.0.0.1 and every client is refused. The
    image carries no iproute2, so the flag is set the way ifconfig sets it.
    Returns True when it changed the flag.
    """
    request = struct.pack("16sH22x", name.encode(), 0)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as handle:
            flags = struct.unpack_from("16sH", fcntl.ioctl(handle.fileno(), SIOCGIFFLAGS, request))[1]
            if flags & IFF_UP:
                return False
            fcntl.ioctl(handle.fileno(), SIOCSIFFLAGS, struct.pack("16sH22x", name.encode(), flags | IFF_UP))
            return True
    except OSError as error:
        raise WebError(f"cannot bring {name} up: {error}") from error


def wait_for_port(port: int, deadline: float, host: str = "127.0.0.1") -> None:
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(1.0)
            if probe.connect_ex((host, port)) == 0:
                return
        time.sleep(0.2)
    raise WebError(f"nothing is listening on {host}:{port}")


def clear_display(display: str) -> list[Path]:
    """Remove what a previous boot left behind for this display number.

    The image is a disk, so /tmp can hold the last boot's lock and socket; an
    X server that finds them refuses to start, and a client that finds the
    socket thinks one did.
    """
    number = display.lstrip(":").split(".")[0]
    stale = [Path(f"/tmp/.X{number}-lock"), Path(f"/tmp/.X11-unix/X{number}")]
    removed = []
    for path in stale:
        try:
            if path.exists() or path.is_symlink():
                path.unlink()
                removed.append(path)
        except OSError:
            continue
    return removed


def wait_for_x_socket(display: str, deadline: float, server: subprocess.Popen | None = None) -> None:
    number = display.lstrip(":").split(".")[0]
    socket_path = Path(f"/tmp/.X11-unix/X{number}")
    while time.time() < deadline:
        if server is not None and server.poll() is not None:
            raise WebError(f"the X server exited with status {server.returncode}")
        if socket_path.exists():
            return
        time.sleep(0.2)
    raise WebError(f"the X server did not create {socket_path}")


def window_tree(display: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed helper, no caller data
        [XWININFO, "-display", display, "-root", "-tree"],
        capture_output=True, text=True, timeout=30,
    )
    return result.stdout


def wait_for_title(display: str, title: str, deadline: float,
                   process: subprocess.Popen | None = None) -> str:
    """Wait until a window carries the page title, and return that line.

    A browser that dies while we wait is reported with its exit status: a web
    process that crashes says nothing on its own, and the status is the only
    thing that tells a crash apart from a slow start.
    """
    wanted = f'"{title}"'
    while time.time() < deadline:
        for line in window_tree(display).splitlines():
            if wanted in line:
                return line.strip()
        if process is not None and process.poll() is not None:
            raise WebError(f"the browser exited with status {process.returncode} before the page loaded")
        time.sleep(0.5)
    raise WebError(f"no window ever carried the title {title}")


def capture(display: str, path: Path) -> Frame:
    result = subprocess.run(  # noqa: S603 - fixed helper, no caller data
        [XWD, "-display", display, "-root", "-silent", "-out", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise WebError(f"xwd failed: {(result.stderr or result.stdout).strip()}")
    return parse_xwd(path.read_bytes())


def open_keyboard() -> int:
    """The keyboard momoui would use: the device that reports KEY_A."""
    wanted = (1 << KEY_1) | (1 << KEY_Q)
    for device in sorted(Path("/sys/class/input").glob("event*")):
        node = Path("/dev/input") / device.name
        if not node.exists():
            continue
        try:
            fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            # EVIOCGBIT(EV_KEY) = 0x80084521 for the key bitmap
            bitmap = fcntl.ioctl(fd, 0x80084521, bytes(96))
        except OSError:
            os.close(fd)
            continue
        bits = int.from_bytes(bitmap, "little")
        if bits & wanted == wanted:
            return fd
        os.close(fd)
    return -1


def read_keys(fd: int) -> list[int]:
    keys: list[int] = []
    while True:
        try:
            chunk = os.read(fd, 24 * 32)
        except BlockingIOError:
            return keys
        except OSError:
            return keys
        if not chunk:
            return keys
        for offset in range(0, len(chunk) - 23, 24):
            _sec, _usec, kind, code, value = struct.unpack_from("<qqHHi", chunk, offset)
            if kind == 1 and value == 1:
                keys.append(code)
    return keys


def start(argv: list[str], environment: dict[str, str] | None = None) -> subprocess.Popen:
    return subprocess.Popen(  # noqa: S603 - fixed helpers, no caller data
        argv, stdout=sys.stdout, stderr=sys.stderr, env=environment or os.environ.copy(),
    )


def browser_environment(display: str) -> dict[str, str]:
    environment = os.environ.copy()
    environment.setdefault("HOME", "/root")
    environment.update({
        "DISPLAY": display,
        "XDG_RUNTIME_DIR": "/run/momo",
        "XDG_CACHE_HOME": "/tmp/momo-cache",
        "XDG_CONFIG_HOME": "/tmp/momo-config",
        "GDK_BACKEND": "x11",
        # No GPU behind Xvfb: keep WebKit on the software paths it can actually
        # take here instead of waiting on a compositor that will never appear.
        "WEBKIT_DISABLE_COMPOSITING_MODE": "1",
        "WEBKIT_DISABLE_DMABUF_RENDERER": "1",
        "LIBGL_ALWAYS_SOFTWARE": "1",
        # The image has no bubblewrap, so WebKit's own sandbox cannot be built;
        # this keeps it from trying and taking the web process down with it.
        "WEBKIT_FORCE_SANDBOX": "0",
        "WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS": "1",
        "GSK_RENDERER": "cairo",
    })
    return environment


def run(args: argparse.Namespace) -> int:
    for directory in ("/run/momo", "/tmp/momo-cache", "/tmp/momo-config"):
        Path(directory).mkdir(parents=True, exist_ok=True)
    log("momoweb: start")
    fd, geometry = open_framebuffer(args.framebuffer, args.width, args.height)
    log(f"momoweb: framebuffer {geometry.width}x{geometry.height} "
        f"{geometry.bits_per_pixel}bpp stride={geometry.stride}")
    width, height = geometry.width, geometry.height

    children: list[subprocess.Popen] = []
    try:
        if bring_up_loopback():
            log("momoweb: loopback brought up")
        log(f"momoweb: png decode {check_image_decoding(Path('/run/momo'))}")
        environment = browser_environment(args.display)
        environment["PYTHONPATH"] = UI_PACKAGE_PATH
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        server = start([PYTHON, "-m", "intelligence.ui", "--port", str(args.port)], environment)
        children.append(server)
        wait_for_port(args.port, time.time() + args.timeout)
        url = f"http://127.0.0.1:{args.port}/"
        log(f"momoweb: server url {url}")

        with urllib.request.urlopen(f"{url}api/status", timeout=30) as response:
            log(f"momoweb: server status {response.read(400).decode('utf-8', 'replace')}")

        if not Path(XVFB).is_file():
            raise WebError(f"no X server at {XVFB}")
        for stale in clear_display(args.display):
            log(f"momoweb: removed a stale {stale}")
        xvfb = start([XVFB, args.display, "-screen", "0", f"{width}x{height}x24",
                      "-nolisten", "tcp"], environment)
        children.append(xvfb)
        wait_for_x_socket(args.display, time.time() + args.timeout, xvfb)
        log(f"momoweb: x server {args.display} {width}x{height}x24")

        if Path(WINDOW_MANAGER).is_file():
            children.append(start([WINDOW_MANAGER, "-use_titlebar", "no"], environment))
            time.sleep(1.0)

        if not Path(BROWSER).is_file():
            raise WebError(f"no WebKit browser at {BROWSER}")
        browser = start([BROWSER, "--geometry", f"{width}x{height}+0+0", url], environment)
        children.append(browser)
        log(f"momoweb: webkit pid {browser.pid} {BROWSER}")

        line = wait_for_title(args.display, PAGE_TITLE, time.time() + args.timeout, browser)
        log(f"momoweb: webkit window {line}")

        # The page fills its cards from /api/status on load; give that round trip
        # a moment before the frame that gets recorded as the proof.
        time.sleep(args.settle)
        dump = Path("/run/momo/screen.xwd")
        frame = capture(args.display, dump)
        rows = blit(fd, geometry, frame)
        digest = hashlib.sha256(frame.pixels).hexdigest()
        log(f"momoweb: WEB READY frame=1 rows={rows} sha256={digest}")

        keyboard = open_keyboard()
        if keyboard < 0:
            log("momoweb: no keyboard device; keys are ignored")
        frames = 1
        while frames < args.frames:
            ready, _, _ = select.select([keyboard] if keyboard >= 0 else [], [], [], args.interval)
            if ready:
                for key in read_keys(keyboard):
                    if key == KEY_Q:
                        log("momoweb: key q, powering off")
                        return power_off(children)
                    if key == KEY_1:
                        log("momoweb: key 1, handing the screen back to momoui")
                        stop(children)
                        os.execv(NATIVE_SHELL, [NATIVE_SHELL])
            frame = capture(args.display, dump)
            rows = blit(fd, geometry, frame)
            frames += 1
            log(f"momoweb: WEB READY frame={frames} rows={rows} sha256={hashlib.sha256(frame.pixels).hexdigest()}")
        return 0
    finally:
        if fd >= 0:
            os.close(fd)
        stop(children)


def power_off(children: list[subprocess.Popen]) -> int:
    stop(children)
    subprocess.run([POWEROFF], check=False)  # noqa: S603 - busybox poweroff in the image
    return 0


def stop(children: list[subprocess.Popen]) -> None:
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--display", default=":0", help="X display the browser runs on")
    parser.add_argument("--port", type=int, default=8080, help="loopback port the interface binds")
    parser.add_argument("--framebuffer", default="/dev/fb0", help="framebuffer device, or a file in a test")
    parser.add_argument("--width", type=int, default=720, help="width when the framebuffer is a plain file")
    parser.add_argument("--height", type=int, default=1280, help="height when the framebuffer is a plain file")
    parser.add_argument("--timeout", type=float, default=240.0, help="seconds each startup step may take")
    parser.add_argument("--settle", type=float, default=6.0, help="seconds to wait after the page loads")
    parser.add_argument("--interval", type=float, default=2.0, help="seconds between frames")
    parser.add_argument("--frames", type=int, default=1, help="frames to copy before returning (0 keeps the screen)")
    args = parser.parse_args(argv)
    if shutil.which(PYTHON) is None and not Path(PYTHON).exists():
        raise SystemExit(f"no python at {PYTHON}")
    try:
        return run(args)
    except WebError as error:
        log(f"momoweb: failed: {error}")
        if os.getpid() == 1:
            # This process is init: returning would panic the kernel. Hand the
            # screen back to the shell that can draw, and say why.
            log("momoweb: handing the screen back to momoui")
            try:
                os.execv(NATIVE_SHELL, [NATIVE_SHELL])
            except OSError as exec_error:
                log(f"momoweb: could not start {NATIVE_SHELL}: {exec_error}")
                subprocess.run(["/sbin/reboot", "-f"], check=False)  # noqa: S603
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
