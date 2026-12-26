#!/usr/bin/env python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Build the MOMO OS x86_64 boot image without root and without Buildroot.

The Buildroot target in ``docs/BOOTABLE_IMAGE.md`` needs a full Buildroot build
before anything can boot. This target reaches the same place from pinned
upstream artifacts and the tools a normal Linux desktop already has:

    python3 board/momo/x86_64/build_image.py --out build/x86_64

It writes ``momo-x86_64.img`` (an ext4 root filesystem), ``vmlinuz`` (the
kernel it boots) and ``manifest.json`` (every input and output hash, the kernel
command line, the QEMU command line used to run it). Nothing is installed
system-wide and no step needs root: the image is populated by ``mke2fs -d``,
which copies a directory tree into a fresh filesystem.

Inputs are pinned by URL and SHA-256 in ``pins.json`` and cached under
``--cache``. A download that does not match its pinned hash stops the build.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PINS = HERE / "pins.json"
OVERLAY = HERE / "rootfs"
INIT = HERE / "init" / "momo-init"
UI_DIR = HERE / "ui"
RENDER = UI_DIR / "render_strings.py"

# The web interface and the browser that shows it. ``web_packages.json`` pins
# every Debian package the stack needs by URL and SHA-256, the same way
# ``pins.json`` pins the kernel: the build never installs anything system-wide.
WEB_PINS = HERE / "web_packages.json"
WEB_CACHE = "web"
UI_SOURCE = ROOT / "intelligence"
MOMOWEB = HERE / "web" / "momoweb.py"
WEB_UI_PATH = "usr/lib/momo"

# gdk-pixbuf finds its image loaders through a text cache that dpkg builds with
# a helper jammy no longer ships (libgdk-pixbuf2.0-bin carries only csource,
# pixdata and the thumbnailer). Without the cache GTK cannot decode anything
# and aborts on its first icon, so the build writes the cache itself, from the
# loader modules it just unpacked. The metadata below is what the loaders
# declare, in the format gdk-pixbuf's own cache uses. PNG, JPEG and the other
# built-in formats are compiled into libgdk-pixbuf and need no entry.
LOADER_DIR = "usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders"
LOADER_CACHE = "usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders.cache"
LOADER_META: dict[str, tuple[str, ...]] = {
    "libpixbufloader-ani.so": (
        '"ani" 4 "gdk-pixbuf" "Windows animated cursor" "LGPL"',
        '"application/x-navi-animation" ""',
        '"ani" ""',
        '"RIFF    ACON" "    xxxx    " 100',
    ),
    "libpixbufloader-bmp.so": (
        '"bmp" 5 "gdk-pixbuf" "BMP" "LGPL"',
        '"image/bmp" "image/x-bmp" "image/x-MS-bmp" ""',
        '"bmp" ""',
        '"BM" "" 100',
    ),
    "libpixbufloader-gif.so": (
        '"gif" 4 "gdk-pixbuf" "GIF" "LGPL"',
        '"image/gif" ""',
        '"gif" ""',
        '"GIF8" "" 100',
    ),
    "libpixbufloader-icns.so": (
        '"icns" 4 "gdk-pixbuf" "MacOS X icon" "GPL"',
        '"image/x-icns" ""',
        '"icns" ""',
        '"icns" "" 100',
    ),
    "libpixbufloader-ico.so": (
        '"ico" 5 "gdk-pixbuf" "Windows icon" "LGPL"',
        '"image/x-icon" "image/x-ico" "image/x-win-bitmap" "image/vnd.microsoft.icon" '
        '"application/ico" "image/ico" "image/icon" "text/ico" ""',
        '"ico" "cur" ""',
        '"  \\001   " "zz znz" 100',
        '"  \\002   " "zz znz" 100',
    ),
    "libpixbufloader-pnm.so": (
        '"pnm" 4 "gdk-pixbuf" "PNM/PBM/PGM/PPM" "LGPL"',
        '"image/x-portable-anymap" "image/x-portable-bitmap" "image/x-portable-graymap" '
        '"image/x-portable-pixmap" ""',
        '"pnm" "pbm" "pgm" "ppm" ""',
        '"P1" "" 100',
        '"P2" "" 100',
        '"P3" "" 100',
        '"P4" "" 100',
        '"P5" "" 100',
        '"P6" "" 100',
    ),
    "libpixbufloader-qtif.so": (
        '"qtif" 4 "gdk-pixbuf" "QuickTime" "LGPL"',
        '"image/x-quicktime" "image/qtif" ""',
        '"qtif" "qif" ""',
        '"abcdidsc" "xxxx    " 100',
        '"abcdidat" "xxxx    " 100',
    ),
    "libpixbufloader-svg.so": (
        '"svg" 6 "gdk-pixbuf" "Scalable Vector Graphics" "LGPL"',
        '"image/svg+xml" "image/svg" "image/svg-xml" "image/vnd.adobe.svg+xml" '
        '"text/xml-svg" "image/svg+xml-compressed" ""',
        '"svg" "svgz" "svg.gz" ""',
        '" <svg" "*    " 100',
        '" <!DOCTYPE svg" "*             " 100',
    ),
    "libpixbufloader-tga.so": (
        '"tga" 4 "gdk-pixbuf" "Targa" "LGPL"',
        '"image/x-tga" ""',
        '"tga" "targa" ""',
        '" \\001\\001" "x  " 100',
        '" \\001\\t" "x  " 100',
        '"  \\002" "xz " 99',
        '"  \\003" "xz " 100',
        '"  \\n" "xz " 100',
        '"  \\v" "xz " 100',
    ),
    "libpixbufloader-tiff.so": (
        '"tiff" 5 "gdk-pixbuf" "TIFF" "LGPL"',
        '"image/tiff" ""',
        '"tiff" "tif" ""',
        '"MM *" "  z " 100',
        '"II* " "   z" 100',
        '"II* \\020   CR\\002 " "   z zzz   z" 0',
    ),
    "libpixbufloader-xbm.so": (
        '"xbm" 4 "gdk-pixbuf" "XBM" "LGPL"',
        '"image/x-xbitmap" ""',
        '"xbm" ""',
        '"#define " "" 100',
        '"/*" "" 50',
    ),
    "libpixbufloader-xpm.so": (
        '"xpm" 4 "gdk-pixbuf" "XPM" "LGPL"',
        '"image/x-xpixmap" ""',
        '"xpm" ""',
        '"/* XPM */" "" 100',
    ),
}

# Modules the shell needs, as (path inside the modules package, name in image).
MODULES = (
    ("drivers/video/fbdev/core/syscopyarea.ko", "syscopyarea.ko"),
    ("drivers/video/fbdev/core/sysfillrect.ko", "sysfillrect.ko"),
    ("drivers/video/fbdev/core/sysimgblt.ko", "sysimgblt.ko"),
    ("drivers/video/fbdev/core/fb_sys_fops.ko", "fb_sys_fops.ko"),
    ("drivers/media/rc/rc-core.ko", "rc-core.ko"),
    ("drivers/media/cec/core/cec.ko", "cec.ko"),
    ("drivers/virtio/virtio_dma_buf.ko", "virtio_dma_buf.ko"),
    ("drivers/gpu/drm/drm.ko", "drm.ko"),
    ("drivers/gpu/drm/drm_kms_helper.ko", "drm_kms_helper.ko"),
    ("drivers/gpu/drm/ttm/ttm.ko", "ttm.ko"),
    ("drivers/gpu/drm/drm_ttm_helper.ko", "drm_ttm_helper.ko"),
    ("drivers/gpu/drm/virtio/virtio-gpu.ko", "virtio-gpu.ko"),
)

# Busybox applets the init and the shell use. The Ubuntu base root filesystem
# has no insmod, no poweroff and no dmesg.
APPLETS = ("insmod", "poweroff", "reboot", "mount", "umount", "dmesg", "sh", "cat", "ls", "sleep",
           "ifconfig")

IMAGE_FLOOR_MB = 512
IMAGE_HEADROOM_MB = 384
KERNEL_CMDLINE = "root=/dev/sda rw init=/sbin/momo-init console=ttyS0 panic=5"


class BuildError(RuntimeError):
    pass


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_pins(path: Path = PINS) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def fetch(artifact: dict, cache: Path, offline: bool = False) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / artifact["filename"]
    if target.is_file():
        if sha256_of(target) == artifact["sha256"]:
            return target
        raise BuildError(f"{target} does not match its pinned SHA-256; remove it and build again")
    if offline:
        raise BuildError(f"{target} is missing and --offline was given")
    print(f"  fetching {artifact['url']}")
    partial = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(artifact["url"], timeout=120) as response, partial.open("wb") as handle:
        shutil.copyfileobj(response, handle)
    digest = sha256_of(partial)
    if digest != artifact["sha256"]:
        partial.unlink()
        raise BuildError(f"{artifact['filename']} downloaded with SHA-256 {digest}, expected {artifact['sha256']}")
    partial.rename(target)
    return target


def extract_deb(deb: Path, destination: Path) -> None:
    if shutil.which("dpkg-deb") is None:
        raise BuildError("dpkg-deb is required to unpack the pinned Debian packages")
    destination.mkdir(parents=True, exist_ok=True)
    subprocess.run(["dpkg-deb", "-x", str(deb), str(destination)], check=True)


def extract_tarball(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as handle:
        for member in handle.getmembers():
            # A root filesystem tarball carries device nodes and hard links that
            # an unprivileged build cannot create. devtmpfs builds /dev at boot
            # and the affected hard links are duplicate tools, so skipping them
            # costs nothing and keeps the build rootless.
            try:
                handle.extract(member, destination)
            except (OSError, PermissionError):
                continue


def build_ui(build_dir: Path) -> Path:
    """Render the Arabic atlas and compile the shell against it."""
    ui_build = build_dir / "ui"
    print("  rendering the Arabic atlas")
    subprocess.run([sys.executable, str(RENDER), "--out", str(ui_build)], check=True, cwd=str(ROOT))
    binary = ui_build / "momoui"
    print("  compiling momoui")
    subprocess.run(
        ["gcc", "-static", "-O2", "-Wall", "-Wextra", "-I", str(ui_build),
         "-o", str(binary), str(UI_DIR / "momoui.c"), "-lm"],
        check=True,
        cwd=str(ui_build),
    )
    return binary


def load_web_pins(path: Path = WEB_PINS) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["packages"]


def fetch_web_stack(cache: Path, offline: bool = False) -> list[Path]:
    """Download every pinned package the web stack needs, in install order."""
    debs = []
    for artifact in load_web_pins():
        debs.append(fetch(artifact, cache / WEB_CACHE, offline=offline))
    return debs


def unpack_web_packages(stage: Path, debs: list[Path]) -> None:
    """Unpack the pinned packages into the image.

    There is no dpkg in the image and no package database: the packages are
    unpacked in dependency order and the caches dpkg would have built (the
    linker cache, the font cache, the GIO module cache) are rebuilt at boot by
    ``momo-init``, which is the only place that knows the final paths.

    This runs before the shell is installed on purpose. Ubuntu 22.04's base
    root filesystem merges ``/bin`` and ``/sbin`` into ``/usr``, and some of
    these packages still ship real ``/bin`` and ``/sbin`` directories, so
    unpacking them last replaces those symlinks with directories. Writing the
    shell's own files afterwards puts them where the boot then finds them.
    """
    print(f"  unpacking {len(debs)} web stack packages")
    for deb in debs:
        extract_deb(deb, stage)


def install_web_interface(stage: Path) -> None:
    """Copy the interface and its launcher into the image."""
    target = stage / WEB_UI_PATH / "intelligence"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(UI_SOURCE, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    launcher = stage / "usr" / "bin" / "momoweb"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(MOMOWEB, launcher)
    launcher.chmod(0o755)


def write_loader_cache(stage: Path) -> list[str]:
    """Write gdk-pixbuf's loader cache from the loader modules in the image.

    Only modules that are really there get an entry, and a module this table
    does not describe is reported instead of silently dropped.
    """
    directory = stage / LOADER_DIR
    if not directory.is_dir():
        return []
    blocks = [f"# GdkPixbuf Image Loader Modules file\n"
              f"# Written by board/momo/x86_64/build_image.py\n"
              f"# LoaderDir = /{LOADER_DIR}\n"]
    written: list[str] = []
    for module in sorted(directory.glob("libpixbufloader-*.so")):
        meta = LOADER_META.get(module.name)
        if meta is None:
            print(f"  no cache entry for {module.name}; left out")
            continue
        blocks.append(f'"/{LOADER_DIR}/{module.name}"\n' + "\n".join(meta) + "\n")
        written.append(module.name)
    target = stage / LOADER_CACHE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(blocks), encoding="utf-8")
    return written


def assemble_rootfs(stage: Path, base_root: Path, busybox: Path, kernel_modules: Path, release: str,
                    momoui: Path, web_debs: list[Path] | None = None) -> None:
    print(f"  staging root filesystem in {stage}")
    extract_tarball(base_root, stage)
    if web_debs:
        unpack_web_packages(stage, web_debs)

    overlay = OVERLAY
    for source in sorted(overlay.rglob("*")):
        if source.is_dir():
            continue
        relative = source.relative_to(overlay)
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    for script in ("etc/init.d/S99momo", "usr/bin/momoctl"):
        (stage / script).chmod(0o755)

    init_target = stage / "sbin" / "momo-init"
    init_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(INIT, init_target)
    init_target.chmod(0o755)

    busybox_target = stage / "bin" / "busybox"
    shutil.copy2(busybox, busybox_target)
    busybox_target.chmod(0o755)
    for applet in APPLETS:
        link = stage / "bin" / applet
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to("busybox")

    modules_dir = stage / "lib" / "modules" / release / "momo"
    modules_dir.mkdir(parents=True, exist_ok=True)
    for source_path, name in MODULES:
        source = kernel_modules / "lib" / "modules" / release / "kernel" / source_path
        if not source.is_file():
            raise BuildError(f"module {source_path} is missing from the pinned kernel modules package")
        shutil.copy2(source, modules_dir / name)

    shell_target = stage / "usr" / "bin" / "momoui"
    shell_target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(momoui, shell_target)
    shell_target.chmod(0o755)

    (stage / "etc" / "hostname").write_text("momo-x86_64\n", encoding="utf-8")
    if web_debs:
        install_web_interface(stage)
        modules = write_loader_cache(stage)
        print(f"  loader cache: {len(modules)} image loaders")

    (stage / "etc" / "fstab").write_text("/dev/sda / ext4 rw,relatime 0 1\nproc /proc proc defaults 0 0\n"
                                         "sysfs /sys sysfs defaults 0 0\ndevtmpfs /dev devtmpfs defaults 0 0\n",
                                         encoding="utf-8")


def image_size_mb(stage: Path) -> int:
    """A filesystem big enough for the tree, with room for the guest to write."""
    total = sum(entry.stat().st_size for entry in stage.rglob("*") if entry.is_file())
    return max(IMAGE_FLOOR_MB, total // (1024 * 1024) + IMAGE_HEADROOM_MB)


def make_image(stage: Path, image: Path) -> None:
    size_mb = image_size_mb(stage)
    print(f"  writing {image} ({size_mb} MB)")
    if image.exists():
        image.unlink()
    with image.open("wb") as handle:
        handle.truncate(size_mb * 1024 * 1024)
    command = ["mke2fs", "-q", "-t", "ext4", "-F", "-L", "momo-root", "-d", str(stage), str(image)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise BuildError(f"mke2fs failed: {result.stderr.strip() or result.stdout.strip()}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="build/x86_64", help="output directory for the image and the manifest")
    parser.add_argument("--cache", default=os.environ.get("MOMO_CACHE", "build/cache"), help="download cache")
    parser.add_argument("--stage", default=None, help="where to assemble the root filesystem tree")
    parser.add_argument("--offline", action="store_true", help="use the cache only; never download")
    parser.add_argument("--plan", action="store_true", help="print the inputs and exit without building")
    parser.add_argument("--no-web", action="store_true",
                        help="leave the web interface and its browser out of the image")
    args = parser.parse_args(argv)

    pins = load_pins()
    out = Path(args.out).resolve()
    cache = Path(args.cache).resolve()

    if args.plan:
        print(f"target: MOMO OS {pins['release']} x86_64")
        for artifact in pins["artifacts"]:
            print(f"  {artifact['name']:<10} {artifact['filename']} sha256={artifact['sha256'][:16]}...")
        print(f"  image from {IMAGE_FLOOR_MB} MB up, sized from the tree, kernel command line: "
              f"{KERNEL_CMDLINE}")
        return 0

    started = time.time()
    out.mkdir(parents=True, exist_ok=True)
    build_dir = out / "build"
    build_dir.mkdir(exist_ok=True)

    print(f"MOMO OS {pins['release']} x86_64 image")
    print(" fetching pinned inputs")
    paths = {}
    for artifact in pins["artifacts"]:
        paths[artifact["name"]] = fetch(artifact, cache, offline=args.offline)
        print(f"  {artifact['name']:<10} {artifact['filename']}")

    unpacked = build_dir / "unpacked"
    if unpacked.exists():
        shutil.rmtree(unpacked)
    for name in ("kernel", "modules", "busybox"):
        extract_deb(paths[name], unpacked / name)

    release = pins["kernel_release"]
    kernel = unpacked / "kernel" / "boot" / f"vmlinuz-{release}"
    if not kernel.is_file():
        raise BuildError(f"the kernel package did not contain boot/vmlinuz-{release}")

    momoui = build_ui(build_dir)

    web_debs: list[Path] = []
    if not args.no_web:
        print(" fetching the pinned web stack")
        web_debs = fetch_web_stack(cache, offline=args.offline)
        print(f"  {len(web_debs)} packages pinned in {WEB_PINS.name}")

    stage = Path(args.stage).resolve() if args.stage else Path(tempfile.mkdtemp(prefix="momo-rootfs-"))
    if stage.exists() and args.stage:
        shutil.rmtree(stage)
    try:
        assemble_rootfs(stage, paths["base"], unpacked / "busybox" / "bin" / "busybox",
                        unpacked / "modules", release, momoui, web_debs)
        image = out / "momo-x86_64.img"
        make_image(stage, image)
    finally:
        if not args.stage:
            shutil.rmtree(stage, ignore_errors=True)

    kernel_out = out / "vmlinuz"
    shutil.copy2(kernel, kernel_out)

    manifest = {
        "release": pins["release"],
        "kernel_release": release,
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seconds": round(time.time() - started, 1),
        "kernel_cmdline": KERNEL_CMDLINE,
        "qemu": pins["qemu"],
        "inputs": {artifact["name"]: {"filename": artifact["filename"], "sha256": artifact["sha256"],
                                      "url": artifact["url"]} for artifact in pins["artifacts"]},
        "web": {
            "packages": len(web_debs),
            "interface": {"path": WEB_UI_PATH + "/intelligence", "files": sum(1 for _ in (UI_SOURCE).rglob("*.py"))},
            "launcher": {"path": "usr/bin/momoweb", "sha256": sha256_of(MOMOWEB)},
        },
        "outputs": {
            "image": {"path": image.name, "sha256": sha256_of(image), "bytes": image.stat().st_size},
            "kernel": {"path": kernel_out.name, "sha256": sha256_of(kernel_out), "bytes": kernel_out.stat().st_size},
            "momoui": {"sha256": sha256_of(momoui), "bytes": momoui.stat().st_size},
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"done in {manifest['seconds']}s")
    print(f"  image  {image}  sha256={manifest['outputs']['image']['sha256'][:16]}...")
    print(f"  kernel {kernel_out}  sha256={manifest['outputs']['kernel']['sha256'][:16]}...")
    print(f"  next: python3 board/momo/x86_64/run_qemu.py --image {image}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BuildError as error:
        print(f"build failed: {error}", file=sys.stderr)
        sys.exit(1)
