# The Android compatibility layer

Android is optional on MOMO. It ships off, the system runs whole without it, and the
owner turns it on when they want it. The three decisions behind that are the
owner's, and this document exists to keep them from drifting:

1. the system ships without Google services, and the person installs what they need;
2. an Android image is downloaded at first use, with the owner's agreement, and is
   not part of the system image;
3. Android is off by default.

## Phase 1: what this phase actually does

Phase 1 answers two questions and starts nothing:

- **What can this host give a container?** `intelligence/compat/probe.py` reads the
  facts (`/proc/filesystems`, `/proc/misc`, `/sys/fs/cgroup`, `/dev/loop-control`,
  `lxc-start`, `WAYLAND_DISPLAY`) and returns a verdict with the missing pieces
  named. Every fact can be handed in, so the verdict is tested on machines that
  have none of them.
- **What would the container be?** `intelligence/compat/config.py` describes it
  precisely: the image as the root filesystem, memory and cpu capped by the kernel
  through cgroup v2, binder and ashmem mounted from the host, a NAT network, and at
  most one shared folder. `start_plan()` returns the commands that would run, or
  raises with the reason they will not: the layer is off, the kernel is missing a
  piece, or there is no image yet.

Neither module runs a command, mounts anything, or needs root. A test asserts that
neither imports `subprocess` or reaches `os.system`.

## What phase 1 does not do

- It does not start a container.
- It does not download an image.
- It does not prove the rendered configuration is correct against a real LXC and a
  real image: the lines come from the documented requirements (binderfs, ashmem,
  cgroup v2, veth NAT), and they are a plan until a device runs them.
- It is not mirrored into the Buildroot overlay yet. The overlay carries the
  runtime packages the image imports (`execution`, `runtime`, `security`); this
  package joins that list when the runtime actually launches a container.

## Phase 2: the parts that need no device

Phase 2 splits in two: what can be built and tested on any machine, and what needs a
device with root. The first half is in `intelligence/compat/image.py`.

- an image is described by a plan: an `https` url, a sha256, an optional size, and a
  name that is a name and not a path;
- nothing downloads without `approved=True`, and nothing in this package collects
  that answer from a person: the screen that asks comes with the container, and the
  code refuses before it;
- the bytes land in a `.part` file, are hashed while they arrive, and only a file
  that matches the digest is renamed into place at 0600 in a 0700 folder. A wrong
  hash, an oversized stream or an empty one leaves nothing behind;
- `verify()` answers whether a file already on disk is the image the plan names, so
  a second start does not fetch it again.

## The screen that asks

`/android` shows the layer's real state and nothing more: off, the kernel pieces this
host is missing (read from the probe, not guessed), whether a source is recorded, and
the exact sentence a start would fail with, which comes from the same function that
would refuse it. Recording a source records the owner's agreement to one `https` url
and one sha256; it does not download, and the page says the download is not wired up.

## The gates before a command runs

`intelligence/compat/runner.py` is the only place that would run `lxc-create` and
`lxc-start`, and it runs them only after four gates pass: the layer is on, the kernel
has what the probe asked for, an image is on disk, and — when a plan is given — the
image matches the sha256 in that plan. Each gate is a test, and each test asserts the
executor was never called.

The executor is a seam. `ProcessExecutor` runs argv without a shell, with a timeout,
and keeps only the tail of the output. The tests hand in a fake executor and assert
the exact argv, so the test suite never starts a container and never needs root. A
failed create stops before start; a timeout is a result, not an exception; a nonzero
code is reported with its number and never translated into success.

## Downloading, once the owner asks twice

Recording a source and downloading an image are two separate yeses. The screen has a
"نزّل الصورة" button that opens a second confirmation, and the route behind it
refuses any request that does not carry `confirm: true`. Before a byte moves the
service checks the layer is on, the kernel is ready and a source is recorded, and the
download itself is hashed and verified by `compat/image.py`. On this host the kernel
gate refuses, which is the honest answer here: nothing has been downloaded.

## The Waydroid images: pinned, checked, unpacked

`intelligence/compat/waydroid.py` holds the images in one place. Every part carries
the filename, the size, the sha256, the official index it came from, the published
download url, and the name and size of the image inside the archive. Nothing else in
the repository carries those numbers.

- **pins are checked, not trusted.** `verify_against_index(part)` reads the published
  JSON and answers whether the pin is still what the channel offers; a pin the channel
  no longer lists answers false. The test suite runs it against a fake index, so a
  stale pin is visible without a download.
- **download.** Each part goes through `compat/image.py`: https only, the owner's
  explicit yes, hashed while it arrives, renamed into place only on a match, 0600 in a
  0700 folder. A size or hash mismatch stops everything before any unpacking.
- **unpack.** Exactly one member comes out of each archive, and it must be the pinned
  name. Its size is checked against the pin, it is written 0600 into a 0700 folder, and
  any other member in the archive — including `../` names — is never written.
- **config.** `config_text` produces the `waydroid.cfg` a real install would write,
  including `ro.hardware.egl=swiftshader` and `ro.hardware.gralloc=default` when the
  device has no supported GPU.
- **assemble.** `assemble_plan` returns the commands that would build the rootfs from
  the two images. They are a plan; nothing runs them here.

`install()` runs all of that behind the same gates as everything else: the owner's yes,
the layer being on, and a kernel that passes the probe. On this host the kernel gate
refuses, so nothing has been downloaded, unpacked or assembled.

### Re-pinning

Each pin records the `.datetime` of the index entry it came from, so a pin says which
build it is instead of only which file name. Today's pins are
`lineage-20.0-20260927-VANILLA-waydroid_x86_64-system.zip` (847,449,341 bytes,
sha256 `0535527…d3bd8a`, published 1790539062) and
`lineage-20.0-20261022-MAINLINE-waydroid_x86_64-vendor.zip` (189,818,691 bytes,
sha256 `91663c3…9648ac`, published 1792667170).

**The array's order is not the answer.** The published index has been served
newest-first, and a cached copy was once served with an older entry first. Choosing
"the newest" therefore means `newest()`, which takes the entry with the greatest
`.datetime` and returns the value it used; it never reads `[0]` or `[-1]`. A test
pins that down with a reversed array and with the newest entry in the middle.

To re-pin: take the entry `newest()` returns, replace that one tuple entry, record its
`.datetime` in `published`, and run `verify_against_index` to prove the pin matches
the channel.

## Building the rootfs: three levels, named honestly

1. **The plan (root, loop mount).** `assemble_plan()` returns the `mount -o loop` and
   `cp -a` commands a real install would run. They need root and they are not run.
2. **Unprivileged assembly (no root).** `assemble_unprivileged()` reads both images
   with `debugfs -R rdump` and writes the tree into a 0700 folder. This one really
   runs, and it is tested against two real ext4 images built by the test itself. What
   it cannot do is restore file ownership: without root the files come out owned by
   the invoking user, and Android expects its own owners. The result says
   `owner_preserved: false` and the note says it plainly — an assembled tree, not a
   bootable one.
3. **Boot.** Starting the container needs a kernel with `binder_linux` and `ashmem`,
   root inside that guest, and a display path. None of that exists on this build host
   (no binderfs, no ashmem, no lxc, no root), so nothing here boots anything.

## Where this is tested: a Linux guest, not the owner's phone

The agreed acceptance path is an x86_64 Linux guest in an emulator or VM, not root on
a physical phone: the images are x86_64, and the guest supplies the kernel pieces and
the privileges. Waydroid documents that route itself
(<https://docs.waydro.id/faq/get-waydroid-to-work-through-a-vm>). The steps that need
that guest are: assembling from the real images with ownership intact, booting the
container, and running one demo Android application.

## Still open, and needs a device

- creating and starting the container from a real image, and proving the rendered
  configuration against a real LXC;
- mounting binderfs and ashmem for real, which needs a kernel that passes the probe
  and root;
- the NAT network and the Wayland window;
- the screen that asks the owner for permission to download, which must show the
  source, the size and the hash before it asks.

None of these are claimed as done anywhere, and the interface says "off", "missing
piece" or "no image yet" rather than anything stronger.

## The honest sentence

The interface never says Android is running when it is not. When the layer is off,
it says off; when the kernel is missing something, it names the piece; when there is
no image, it says the image is not there yet.
