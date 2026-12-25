# MOMO OS — x86_64 boot image (QEMU bring-up)

This target produces a bootable x86_64 image that starts MOMO OS and lands on
the Arabic shell, with no root, no Buildroot and no phone involved.

```sh
python3 board/momo/x86_64/build_image.py --out build/x86_64
python3 board/momo/x86_64/run_qemu.py --image build/x86_64/momo-x86_64.img
```

## What it makes

| Output | What it is |
|---|---|
| `momo-x86_64.img` | 512 MB ext4 root filesystem, populated by `mke2fs -d` |
| `vmlinuz` | the pinned Ubuntu 22.04 generic kernel the image boots |
| `manifest.json` | every input and output hash, the kernel command line, the QEMU settings |

The image contains the Ubuntu 22.04.5 base root filesystem, static busybox,
twelve kernel modules for the virtio GPU and its frame-buffer helpers,
`momoctl`, `/etc/momo-release`, `/etc/init.d/S99momo`, `/sbin/momo-init` and
`/usr/bin/momoui` (the shell).

## Boot path

1. The pinned kernel boots straight from the ext4 image: ext4, `ata_piix` and
   the framebuffer console are built into it, so there is no initramfs.
2. `/sbin/momo-init` mounts `/proc`, `/sys` and `/dev`, loads the modules listed
   in `/etc/momo/modules.load` in the order they are written, releases the
   kernel's framebuffer console, runs `/etc/init.d/S99momo` (which prints
   `MOMO OS READY` once `momoctl boot-check` passes) and then executes
   `/usr/bin/momoui`.
3. `momoui` draws the shell on `/dev/fb0` and takes keys from the keyboard
   (`/dev/input/event*`), falling back to `/dev/ttyS0` on a headless boot.

## The shell

`board/momo/x86_64/ui/momoui.c` is a small framebuffer client: status bar,
home screen with the system app grid, a system status screen and an about
screen. The palette and the wording match the web interface in
`intelligence/ui/`, and the status screen reads the guest itself (`/proc`,
`/proc/mounts`, `statvfs`, the framebuffer geometry, the loaded module list),
so it reports the machine it is running on rather than a fixed picture.

Keys: `1` home, `2` system status, `3` about, left/right arrows cycle,
`backspace` returns home, `q` powers the guest off.

Arabic is drawn from a bitmap atlas that `ui/render_strings.py` renders at build
time with HarfBuzz through Pillow's Raqm support, because the image has no font
engine and no shaping library. The atlas keeps each string's ink offset from the
ascender line, so Arabic, Latin and digits share one baseline. Latin text is set
in DejaVu because Noto Kufi Arabic carries no Latin letters, and the generator
refuses to build if a string uses a character its font cannot draw.

## Requirements

* `dpkg-deb` (to unpack the pinned Debian packages)
* `gcc` (to build the shell)
* `mke2fs` from e2fsprogs
* Python 3.10+ with Pillow built with Raqm, and the Noto Kufi Arabic and DejaVu
  fonts, for the atlas
* `qemu-system-x86_64` for `run_qemu.py`

The staging directory has to sit on a filesystem that supports extended
attributes, because `mke2fs -d` copies them. If the build fails with
`Operation not supported while listing attributes`, pass
`--stage /dev/shm/momo-stage`.

## What this is not

It is a virtual bring-up target, not a phone image and not a distribution. It
does not touch the Android-compatible track, the device ports or the release
signing pipeline, and it proves nothing about ARM hardware.
