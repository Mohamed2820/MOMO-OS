# MOMO OS Bootable Image — x86_64 Bring-up

Two x86_64 paths exist. The **rootless image** below boots straight to the
Arabic MOMO shell from pinned upstream artifacts and needs no Buildroot; the
**Buildroot target** further down is the earlier bring-up that only proves the
kernel and a readiness marker. Use the rootless image to see the system run.

Status: first bootable Linux integration target; experimental and not a phone ROM.

## Rootless x86_64 image with the MOMO shell

Status: builds and boots. Evidence in `docs/evidence/x86_64-boot-2026-12-26/`
(five QEMU screendumps, `run.json` and the build `manifest.json`). The serial
boot log is written into the run directory and is not committed.

```sh
python3 board/momo/x86_64/build_image.py --out build/x86_64
python3 board/momo/x86_64/run_qemu.py --image build/x86_64/momo-x86_64.img
```

* Inputs are pinned by URL and SHA-256 in `board/momo/x86_64/pins.json`: the
  Ubuntu 22.04 generic kernel, only the modules the virtio GPU needs, static
  busybox and the Ubuntu 22.04.5 base root filesystem.
* The root filesystem is populated with `mke2fs -d`, so nothing needs root and
  nothing is installed on the build machine.
* `/sbin/momo-init` brings up `/proc`, `/sys` and `/dev`, loads the modules,
  releases the kernel framebuffer console, runs `S99momo` (`MOMO OS READY`) and
  hands the framebuffer to `momoui`.
* `momoui` is the shell: status bar, app grid, a system status screen that reads
  the running guest, and an about screen. Arabic is drawn from an atlas rendered
  with HarfBuzz at build time; see `board/momo/x86_64/README.md`.
* `run_qemu.py` only passes a run when the serial log carries `MOMO OS READY` and
  `momoui: MOMO UI READY`, no kernel panic appears, and every screen produced a
  screendump.

Recorded run (2026-12-26): kernel `5.15.0-25-generic`, framebuffer
`720x1280 32bpp` on `virtio-gpu`, `MOMO OS READY` and `momoui: MOMO UI READY`
both seen, five screens captured, no panic. The kernel was
`def36a9521cd0dbf9f1d355a4eae7a2fc84a72e255aa4cbe4497b1d0be71cd4b` in both
records. The two image hashes differ: `manifest.json` is the build record and
names `47a0bbbf8a2eed071e9185523adf110b289ce8f1e499c0c64aed3f48c25ecec3`, while
`run.json` is the boot record and the image it actually booted hashed to
`432a0c5d6eb312686b15b5320b8a081ebefb776194b72b5e6d00caeb553a0a6d`. A rebuilt
ext4 image does not hash the same, so the two records describe two builds of
this target.

## What this target is

This target uses the upstream Buildroot distribution builder and its maintained
`qemu_x86_64_defconfig` to produce a minimal Linux kernel and root filesystem.
MOMO-owned startup and diagnostic utilities are added through a root filesystem
overlay. The image is intended to prove the repository can produce and boot a
real Linux system before the Android-compatible and mobile Linux device ports
are attempted.

It is not an AOSP build, Android replacement, production distribution, or
hardware-independent phone image. The x86_64 QEMU target is a controlled
bring-up platform. Each phone still needs its own boot chain, kernel/vendor
support, firmware, device tree and hardware validation.

## Included MOMO components

- `/etc/momo-release`: build identity and track metadata.
- `/etc/init.d/S99momo`: first-boot banner and readiness check.
- `/usr/bin/momoctl`: status, doctor, task-management, version and help commands.
- `/usr/bin/momo-task`: persistent task CLI (create/list/show/transition/self-test).
- `/usr/bin/momo-device`: reports OS/kernel/device identity and conservative hardware capability states.
- `/usr/bin/momo-permissions`: initializes the durable permission journal, displays audit events, and revokes grants.
- `/usr/lib/momo/intelligence/runtime`: bundled task state machine, SQLite task journal, device inventory, and persistent permission broker.
- Python 3 with the SQLite module, enabled in the Buildroot target configuration.
- Build workflow: builds Buildroot, boots the image under QEMU, and requires
  the MOMO readiness marker before uploading artifacts.

## Build and test

Run the GitHub Actions workflow **MOMO OS — x86_64 bootable image** manually
from the Actions tab, or push a change to the bootable image branch.

The workflow downloads the pinned Buildroot release, applies
`qemu_x86_64_defconfig`, injects the MOMO rootfs overlay, builds the kernel
and root filesystem, then boots them with QEMU. A successful job must observe
`MOMO OS READY` in the serial console log.

Artifacts include the kernel, root filesystem, boot log and build metadata.
The image must be treated as experimental and run in a virtual machine only.

## Local QEMU invocation

After a successful workflow artifact download and extraction:

```sh
qemu-system-x86_64 -M pc -m 1024 \
  -kernel bzImage \
  -drive file=rootfs.ext2,if=virtio,format=raw \
  -append "rootwait root=/dev/vda console=ttyS0" \
  -serial stdio -display none
```

## Acceptance criteria

1. Buildroot completes without errors.
2. The kernel and root filesystem artifacts exist and are non-empty.
3. QEMU reaches the MOMO init script.
4. The serial log contains `MOMO OS READY`.
5. The `momoctl` health checks pass during boot, including device inventory, permission database initialization, and an authenticated read-only IPC status request through the unprivileged daemon.
6. Python 3 can import SQLite, create a temporary MOMO task, persist five valid transitions, and restore the completed task.
7. The device inventory command reports the running architecture and leaves unverified hardware capabilities as `unknown`.
8. The persistent permission broker initializes its database and exposes its audit/revocation commands.

A successful QEMU boot validates only this x86_64 virtual target. It does not
establish support for ARM phones or the Samsung Galaxy A17.


## Runtime security integration validation — 2026-11-14

The current development branch adds the durable plan-bound step journal, the execution approval gate, and a local read-only IPC status daemon. The daemon runs under the dedicated `momo-ipc` account, authenticates local peers using Linux `SO_PEERCRED`, enforces bounded protocol frames, applies process limits and `no_new_privs`, and requires a libseccomp syscall denylist before serving the status-only operation.

The x86_64 and AArch64 workflows now include the daemon and require the boot log to show both `MOMO OS READY` and the IPC service marker with tool execution explicitly disabled.

**Evidence boundary:** these additions are not covered by the earlier QEMU acceptance run. A fresh successful run of each workflow is required before claiming that the updated image boots on either virtual target. Neither virtual target proves physical phone compatibility.

## Latest integrated image evidence — 2026-11-14

The execution-gate integration is included in commit `b762dd742e8b3b3ede0e5f98578960446c9b5e25`. Fresh builds passed:
- x86_64: [workflow #43597839201](https://github.com/Mohamed2820/MOMO-OS/actions/runs/43597839201), artifact 14115143750.
- AArch64: [workflow #43597839262](https://github.com/Mohamed2820/MOMO-OS/actions/runs/43597839262), artifact 14114803046.

Both guests reached `MOMO OS READY` and returned the `momo-ipcd` read-only status response with `tool_execution: disabled`. Buildroot cache recovery now forces a Linux package rebuild if the expected kernel image is absent from `output/images`.

These are QEMU virtual targets. They do not establish Android ROM support or compatibility with any physical phone.
