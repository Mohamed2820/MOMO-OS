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
| `momo-x86_64.img` | ext4 root filesystem, populated by `mke2fs -d`, sized from what it holds (about 1.8 GB with the web interface) |
| `vmlinuz` | the pinned Ubuntu 22.04 generic kernel the image boots |
| `manifest.json` | every input and output hash, the kernel command line, the QEMU settings |

The image contains the Ubuntu 22.04.5 base root filesystem, static busybox,
twelve kernel modules for the virtio GPU and its frame-buffer helpers,
`momoctl`, `/etc/momo-release`, `/etc/init.d/S99momo`, `/sbin/momo-init` and
`/usr/bin/momoui` (the shell).

It also carries the web interface and a browser to show it: the `intelligence`
package under `/usr/lib/momo`, python3, WebKitGTK 4.1, Xvfb and the Arabic and
Latin fonts. Those are **333 pinned Debian packages**, listed with their
URL and SHA-256 in `web_packages.json`; the build unpacks them, it never
installs anything on the host. `--no-web` leaves them out and builds the
smaller image the shell alone needs.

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

Keys: `1` home, `2` system status, `3` about, `5` the interface server's live
answer, `4` the browser screen, left/right arrows cycle, `backspace` returns
home, `q` powers the guest off.

Arabic is drawn from a bitmap atlas that `ui/render_strings.py` renders at build
time with HarfBuzz through Pillow's Raqm support. The atlas keeps each string's
ink offset from the ascender line, so Arabic, Latin and digits share one
baseline. Latin text is set in DejaVu because Noto Kufi Arabic carries no Latin
letters, and the generator refuses to build if a string uses a character its
font cannot draw.

## The interface server, in the guest

The image starts `python3 -m intelligence.ui` on `127.0.0.1:8080` at boot, and
key `5` is a screen in the shell that shows what that server says. The shell has
no JSON parser: it sends one `GET /api/status` to the loopback address and reads
four strings out of the answer, so what lands on the framebuffer is the server's
live reply, not a value compiled into the program.

```
[MOMO] loopback up
[MOMO] interface server started on 127.0.0.1:8080
momoui: api bytes=790 runtime=idle provider=groq model=openai/gpt-oss-120b execution=disabled
```

`run_qemu.py` presses `5` and records `07-api-status.png`: the screenshot and the
log line carry the same four values, and they come from the interface server
running in this guest.

## The browser screen, and why it does not work here

Key `4` hands the machine to `/usr/bin/momoweb`, which brings loopback up, starts
`Xvfb :0` at the framebuffer's geometry, opens the interface's URL in
`MiniBrowser` (the WebKitGTK browser) and copies the X root window onto
`/dev/fb0` with `xwd`. Every step of that works and prints what it did:

```
momoweb: framebuffer 720x1280 32bpp stride=2880
momoweb: loopback brought up
momoweb: png decode ok
momoweb: server url http://127.0.0.1:8080/
momoweb: x server :0 720x1280x24
momoweb: webkit pid 177 /usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/MiniBrowser
```

Then WebKit's own web process dies, and the screen never appears:

```
** (MiniBrowser:177): WARNING: WebProcess CRASHED
```

What was established, rather than guessed:

* The web process aborts: `SIGABRT` read from the core's `NT_PRSTATUS`, the
  program counter inside `abort()`, and the nearest frame inside
  `libjavascriptcoregtk`. No message is printed on the console and none is in
  the core.
* The network process is fine: it resolves `127.0.0.1` and completes the TCP
  connection to the interface server.
* It is not a missing library (`ldd` on `WebKitWebProcess`, `WebKitNetworkProcess`
  and `MiniBrowser` resolves everything), not the sandbox (the same abort with
  `WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1`, and with `bubblewrap` removed
  from the image entirely), and not the Gigacage, the JIT, WebAssembly or memory
  overcommit (each turned off, one boot each, no change).
* It is not the WebKit version: `libwebkit2gtk-4.1-0` 2.50.4 and
  `libwebkit2gtk-4.0-37` 2.36.0 abort identically.

**So: the interface server and its API run inside the guest and really answer;
the browser engine does not run under this emulator.** `-cpu max` cannot even be
tested here (QEMU 6.2 asserts in `accel_init_ops_interfaces`). A real device or
KVM is where this screen is expected to work, and the code for it is in place for
that machine. `run_qemu.py --web` presses `4` and records the attempt; the
default run does not, because it cannot pass.

## Requirements

* `dpkg-deb` (to unpack the pinned Debian packages)
* `gcc` (to build the shell)
* `mke2fs` from e2fsprogs
* Python 3.10+ with Pillow built with Raqm, and the Noto Kufi Arabic and DejaVu
  fonts, for the atlas
* `qemu-system-x86_64` for `run_qemu.py`
* nothing else for the web stack: the browser, X and the fonts come out of the
  pinned packages, and the build writes gdk-pixbuf's loader cache itself
  because the helper dpkg would use is not shipped in jammy any more

## Two things that bit this target, kept here so they do not bite again

* **The base root filesystem merges `/bin` and `/sbin` into `/usr`.** Some of
  the pinned packages still ship real `/bin` and `/sbin` directories, and
  unpacking one of those turns the symlinks into directories: everything the
  build had already written under `/bin` and `/sbin` disappears from the
  kernel's view, and the guest panics with `Requested init /sbin/momo-init
  failed`. The packages are therefore unpacked **before** the shell's own files
  are written.
* **gdk-pixbuf finds its loaders through a text cache.** Without it GTK aborts
  on the first icon with `Unrecognized image file format`. `build_image.py`
  writes the cache from the loader modules it unpacked, and a test compares
  every entry against a cache gdk-pixbuf generated on a real host. PNG and JPEG
  are compiled into `libgdk-pixbuf` itself, so they have no entry and need
  none.

The staging directory has to sit on a filesystem that supports extended
attributes, because `mke2fs -d` copies them. If the build fails with
`Operation not supported while listing attributes`, pass
`--stage /dev/shm/momo-stage`.

## What this is not

It is a virtual bring-up target, not a phone image and not a distribution. It
does not touch the Android-compatible track, the device ports or the release
signing pipeline, and it proves nothing about ARM hardware.
