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

## Phase 2 and after

Phase 2 is the container itself: creating it from a real image, mounting binderfs,
bringing up the NAT network, and a window through Wayland. It needs a device with a
kernel that passes the probe, which is why the probe came first.

## The honest sentence

The interface never says Android is running when it is not. When the layer is off,
it says off; when the kernel is missing something, it names the piece; when there is
no image, it says the image is not there yet.
