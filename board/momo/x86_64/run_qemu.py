#!/usr/bin/env python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Boot the MOMO OS x86_64 image under QEMU and record what the screen showed.

    python3 board/momo/x86_64/run_qemu.py --image build/x86_64/momo-x86_64.img \
        --out docs/evidence/x86_64-boot

The runner boots the image headless, waits for the markers the guest prints on
the serial console, drives the shell's keys through the QEMU monitor and saves
a real screendump of every screen. A run only counts as a pass when the serial
log contains ``MOMO OS READY`` and ``momoui: MOMO UI READY``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KERNEL_CMDLINE = "root=/dev/sda rw init=/sbin/momo-init console=ttyS0 panic=5"
SCREENS = (
    # (key to send, marker to wait for, screenshot name, description)
    (None, "momoui: screen=splash", "01-splash", "boot splash while the shell starts"),
    (None, "momoui: MOMO UI READY", "02-home", "home screen after boot"),
    ("2", "momoui: screen=status", "03-status", "system status, read from the running guest"),
    ("3", "momoui: screen=about", "04-about", "about the running image"),
    ("1", "momoui: screen=home", "05-home-again", "back to home with the arrow/1 key"),
    ("5", "momoui: screen=api", "07-api-status",
     "the shell's screen for the interface server's live /api/status answer"),
)

# Pressing 4 hands the machine to the web interface: the launcher starts the
# interface, opens it in WebKit and copies the X server's screen onto the
# framebuffer. The marker means the pixels are already on /dev/fb0.
WEB_SCREEN = (
    "4", "momoweb: WEB READY", "06-web-interface",
    "the MOMO web interface, drawn by WebKit in the guest and copied to the framebuffer",
)


class Monitor:
    """The QEMU human monitor over a unix socket."""

    def __init__(self, path: Path):
        self.path = path
        self.socket = None

    def connect(self, timeout: float = 20.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.path.exists():
                try:
                    self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.socket.connect(str(self.path))
                    self.socket.settimeout(5)
                    time.sleep(0.3)
                    self._drain()
                    return
                except OSError:
                    time.sleep(0.2)
            time.sleep(0.1)
        raise RuntimeError("could not connect to the QEMU monitor")

    def _drain(self) -> str:
        chunks = []
        while True:
            try:
                data = self.socket.recv(65536)
            except TimeoutError:
                break
            if not data:
                break
            chunks.append(data)
        return b"".join(chunks).decode("utf-8", "replace")

    def run(self, command: str, pause: float = 0.4) -> str:
        self.socket.sendall((command + "\n").encode())
        time.sleep(pause)
        return self._drain()

    def close(self) -> None:
        if self.socket:
            try:
                self.socket.sendall(b"quit\n")
            except OSError:
                pass
            self.socket.close()


def find_qemu(explicit: str | None) -> Path:
    candidate = explicit or os.environ.get("MOMO_QEMU") or shutil.which("qemu-system-x86_64")
    if not candidate:
        raise SystemExit("qemu-system-x86_64 not found; pass --qemu or set MOMO_QEMU")
    return Path(candidate).resolve()


def qemu_environment(binary: Path) -> dict:
    """Point QEMU at its own modules and libraries when it runs from a prefix."""
    environment = dict(os.environ)
    prefix = binary.parent.parent
    library_dir = prefix / "lib" / "x86_64-linux-gnu"
    module_dir = library_dir / "qemu"
    if library_dir.is_dir():
        environment.setdefault("LD_LIBRARY_PATH", str(library_dir))
    if module_dir.is_dir():
        environment.setdefault("QEMU_MODULE_DIR", str(module_dir))
    return environment


def bios_dir(binary: Path) -> Path | None:
    for candidate in (binary.parent.parent / "share" / "qemu", Path("/usr/share/qemu")):
        if (candidate / "bios-256k.bin").is_file():
            return candidate
    return None


def to_png(ppm: Path, png: Path) -> bool:
    try:
        from PIL import Image
    except ImportError:
        return False
    Image.open(ppm).save(png)
    ppm.unlink()
    return True


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def wait_for(log: Path, marker: str, deadline: float, poll: float = 0.1) -> bool:
    while time.time() < deadline:
        if log.exists() and marker in log.read_text(errors="replace"):
            return True
        time.sleep(poll)
    return False


def recorded_command(command: list[str], *, binary: Path, bios: Path | None, image: Path,
                     kernel: Path, boot_log: Path, monitor: Path) -> str:
    """The QEMU command line as evidence, with this machine's own paths taken out.

    A committed run record should name the artifacts it booted, not the directory
    the build happened in.
    """
    replacements = [
        (str(monitor), "<monitor-socket>"),
        (str(boot_log), boot_log.name),
        (str(image), image.name),
        (str(kernel), kernel.name),
        (str(binary), binary.name),
    ]
    if bios is not None:
        replacements.append((str(bios), "<qemu-share>"))
    text = " ".join(command)
    for absolute, name in sorted(replacements, key=lambda item: len(item[0]), reverse=True):
        text = text.replace(absolute, name)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--image", required=True, help="the ext4 root filesystem built by build_image.py")
    parser.add_argument("--kernel", default=None, help="vmlinuz to boot (default: next to the image)")
    parser.add_argument("--out", default="build/x86_64/run", help="directory for the boot log and screenshots")
    parser.add_argument("--qemu", default=None, help="qemu-system-x86_64 to run")
    parser.add_argument("--timeout", type=float, default=600.0, help="seconds to wait for the shell")
    parser.add_argument("--memory", type=int, default=1280, help="guest RAM in MB")
    parser.add_argument("--web", action="store_true",
                        help="also press 4 and record the browser screen (WebKit aborts under "
                             "this emulator; see board/momo/x86_64/README.md)")
    parser.add_argument("--keep-running", action="store_true", help="leave the guest running after the screenshots")
    args = parser.parse_args(argv)

    image = Path(args.image).resolve()
    if not image.is_file():
        raise SystemExit(f"no image at {image}")
    kernel = Path(args.kernel).resolve() if args.kernel else image.parent / "vmlinuz"
    if not kernel.is_file():
        raise SystemExit(f"no kernel at {kernel}")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for stale in list(out.glob("*.png")) + list(out.glob("*.ppm")) + [out / "boot.log"]:
        if stale.exists():
            stale.unlink()

    binary = find_qemu(args.qemu)
    screens = SCREENS + (WEB_SCREEN,) if args.web else SCREENS
    # The monitor socket lives outside the output directory: network and
    # container filesystems can refuse AF_UNIX binds, and the socket is not
    # evidence anyway.
    monitor_path = Path(tempfile.gettempdir()) / f"momo-qemu-{os.getpid()}.sock"
    if monitor_path.exists():
        monitor_path.unlink()
    boot_log = out / "boot.log"

    command = [
        str(binary), "-M", "pc", "-m", str(args.memory), "-accel", "tcg", "-nic", "none",
        "-vga", "none", "-device", "virtio-gpu-pci,xres=720,yres=1280", "-display", "none",
        "-kernel", str(kernel),
        "-drive", f"file={image},format=raw,if=ide",
        "-append", KERNEL_CMDLINE,
        "-serial", f"file:{boot_log}",
        "-monitor", f"unix:{monitor_path},server,nowait",
        "-no-reboot",
    ]
    bios = bios_dir(binary)
    if bios:
        command[command.index("-kernel"):command.index("-kernel")] = ["-L", str(bios)]

    print("booting:", " ".join(command))
    process = subprocess.Popen(command, env=qemu_environment(binary))
    started = time.time()
    screenshots = []
    monitor = Monitor(monitor_path)
    try:
        deadline = started + args.timeout
        monitor.connect()
        for key, marker, name, description in screens:
            if key:
                monitor.run(f"sendkey {key}")
            if not wait_for(boot_log, marker, deadline):
                print(f"  missing marker: {marker}", file=sys.stderr)
                break
            ppm = out / f"{name}.ppm"
            monitor.run(f"screendump {ppm}", pause=0.2)
            for _ in range(40):
                if ppm.exists() and ppm.stat().st_size > 0:
                    break
                time.sleep(0.1)
            png = out / f"{name}.png"
            converted = to_png(ppm, png) if ppm.exists() else False
            record = {
                "name": name,
                "description": description,
                "marker": marker,
                "file": png.name if converted else ppm.name,
                "bytes": (png if converted else ppm).stat().st_size if (png if converted else ppm).exists() else 0,
            }
            screenshots.append(record)
            print(f"  {name}: {record['file']} ({record['bytes']} bytes)")

        text = boot_log.read_text(errors="replace") if boot_log.exists() else ""
        ready = "MOMO OS READY" in text
        ui_ready = "momoui: MOMO UI READY" in text
        crashed = "Kernel panic" in text or "Oops:" in text or "Call Trace" in text
        fb_line = next((line for line in text.splitlines() if "momoui: framebuffer" in line), "")
        web_line = next((line for line in text.splitlines() if line.startswith("momoweb: WEB READY")), "")
        api_line = next((line for line in text.splitlines() if line.startswith("momoui: api ")), "")
        kernel_line = next((line for line in text.splitlines() if "Linux version" in line), "")

        if not args.keep_running:
            monitor.run("sendkey q", pause=0.5)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
    finally:
        monitor.close()
        if process.poll() is None:
            process.kill()

    evidence = {
        "passed": ready and ui_ready and not crashed and len(screenshots) == len(screens),
        "boot_ready": ready,
        "ui_ready": ui_ready,
        "crashed": crashed,
        "seconds": round(time.time() - started, 1),
        "kernel": kernel_line,
        "framebuffer": fb_line,
        "web_interface": web_line,
        "api_status": api_line,
        "kernel_cmdline": KERNEL_CMDLINE,
        "qemu_command": recorded_command(command, binary=binary, bios=bios, image=image,
                                         kernel=kernel, boot_log=boot_log, monitor=monitor_path),
        "image": {"name": image.name, "sha256": sha256_of(image)},
        "kernel_image": {"name": kernel.name, "sha256": sha256_of(kernel)},
        "screenshots": screenshots,
        "boot_log": boot_log.name,
    }
    (out / "run.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"passed: {evidence['passed']}  ({evidence['seconds']}s)")
    print(f"  {evidence['kernel']}")
    print(f"  {evidence['framebuffer']}")
    return 0 if evidence["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
