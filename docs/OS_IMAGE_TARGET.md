# The OS image target: a third system on a Linux kernel

MOMO is a third system, not a variant of an existing one. Its kernel is Linux,
its user space is MOMO's own, and neither Android nor iOS is underneath it. What
that buys, and what it honestly cannot, is written down here first, because the
rest of the document is about how the image reaches real devices.

## What the system is

- **A Linux kernel, and MOMO's user space on top of it.** The person gets the
  powers Linux gives: a real shell, real processes, a real filesystem, and the
  ability to program the device rather than use it.
- **The feature level of a modern phone OS, without the locks.** A browser, mail,
  search, files, a clock, a terminal, and a store of applications, all built as
  MOMO's own system applications rather than borrowed screens.
- **Android as a guest, never as the base.** Android applications do not run on a
  system that is not Android. They run inside an optional compatibility layer
  (the Waydroid approach: a container carrying Android's own user space on the
  Linux kernel). It is a component a person turns on when they need it, not the
  foundation the system stands on.
- **iOS applications do not run at all.** Apple's platform cannot be executed
  elsewhere, and no layer changes that. What is reachable is the same level of
  feature and permission, built natively.

The architecture that follows from this: Linux kernel, MOMO user space, MOMO
interface, system applications, a terminal isolated by the kernel, and an
optional Android compatibility layer.

## Reaching real devices


## The path

Two existing projects together remove the two jobs that used to make this
impossible for a small team: writing a kernel for each device, and porting each
device's hardware support.

### 1. Project Treble and Generic System Images

Since Android 8, a Treble device separates the vendor implementation (drivers,
firmware, hardware abstraction) from the Android system image behind a stable
vendor interface. A Generic System Image (GSI) is an unmodified AOSP system
image that runs on any such device, flashed into the system partition.

Google documents both: the Treble separation and the GSI programme
(https://developer.android.com/topic/generic-system-image). The GSI is the
mechanism that makes "one system image, many devices" a supported idea rather
than a porting project.

### 2. Halium and libhybris

Halium builds a GNU/Linux system that reuses the device's own Android hardware
abstraction layer, and libhybris lets a Linux user space talk to Android's
bionic-linked vendor libraries. A Linux system can therefore run on a device
without a mainline kernel and without hand-written drivers for its modem,
camera or sensors.

- https://halium.org/
- https://ubports.com/halium

### 3. How the two combine

The practical target is a Linux user space (MOMO's own runtime, interface and
system applications) running on the device's vendor-provided kernel through
Halium's Android container boundary, with the device's own hardware abstraction
supplying the drivers, on any device that is Treble-compatible and has an
unlockable bootloader.

## The limits, stated plainly

1. **An unlocked bootloader is required.** No vendor image, no root exploit and
   no user-space trick replaces it. Without it the device cannot run a system
   image that is not the manufacturer's.
2. **Android 8 or later, and Treble-compatible.** A device without the vendor
   interface cannot take a GSI.
3. **Samsung is the hardest vendor.** Knox records a bootloader unlock in the
   Knox warranty bit, permanently voiding warranty, and Samsung has been
   removing the ability to unlock at all (see below).
4. **Verified boot and AVB must be handled**, not bypassed: an unlocked device
   warns at boot and some features (payments, some banking applications, some
   attestation-dependent services) stop working. MOMO must state this honestly
   to anyone who installs it.
5. **No mainline kernel work is implied.** Halium is what avoids it. A device
   that Halium does not support is a device where the OS image path does not
   apply yet.

## What was established about the Galaxy A17 (SM-A176B)

**The bootloader cannot be unlocked on this device as shipped with One UI 8.**
Three independent sources, all specific to this model:

1. XDA Forums, March 2026: an SM-A176B owner on One UI 8 (build
   `BP2A.250605.031.A3.A176BXXS5BZBE`, Knox 3.12) is told the bootloader cannot
   be unlocked, and that a downgrade to One UI 7 would need a software revision
   of 2 or lower — the device was already at revision 5.
   https://xdaforums.com/t/looking-for-information-on-replacing-the-os-on-an-galaxy-a17.4781683/
2. Reddit r/samsunggalaxy, June 2026: an SM-A176B owner on One UI 8 with bit 5
   reports that no One UI 7 firmware exists for that revision, and the answer
   given is "Not possible."
   https://www.reddit.com/r/samsunggalaxy/comments/1ufa3uc/unlocking_oem_in_sma176b_samsung_galaxy_a17_5g/
3. Samsung's own community, August 2026: a request thread asking Samsung to
   bring OEM unlocking back, naming the Galaxy A17 5G (SM-A176B/DS).
   https://community.samsung.com/in/conversations/galaxy-a/Please-Bring-Back-OEM-Unlocking/r2_22704338

The wider picture is consistent: the bootloader-unlock wall of shame project
records that from One UI 8 Samsung removed bootloader unlocking across models
and regions, and that most Exynos devices are unlockable only on One UI 7 or
earlier.
https://github.com/zenfyrdev/bootloader-unlock-wall-of-shame/blob/main/brands/samsung/README.md

**Consequence: nothing is built on the assumption that the maintainer's phone
will ever run the OS image.** The image path is developed and tested on hardware
and emulators that can actually take it, and the phone runs the application
layer.

### What the owner can check on his own device

Only the device can settle it: Settings → About phone → Software information
shows the One UI version and build number, and Developer options shows whether
an "OEM unlocking" entry exists at all. If the device is still on One UI 7 and
its software revision is 2 or lower, unlocking remains possible; on One UI 8 it
is not.

## Alternatives for real-hardware testing of the image

In order of how quickly they give a real result:

1. **An emulator.** The QEMU x86_64 and AArch64 targets already in this
   repository, plus a GSI in an Android emulator, prove the image path without
   owning a second device.
2. **A device Google explicitly supports for unlocking.** Pixel factory images
   are published with bootloader unlock instructions
   (https://developers.google.com/android/images); the same is true of several
   other vendors that ship an unlockable bootloader on global models.
3. **A used Treble device with an unlockable bootloader**, which is the cheapest
   route to a second hardware target.
4. **A Samsung device on One UI 7 or earlier**, only if its software revision
   allows the downgrade path; this is a dead end for the A17 as shipped.

## Order of work

The two tracks run in parallel and neither blocks the other:

- **Application layer, now.** Runs on any Android device, needs no unlock, and
  is what the interface, the terminal and the system applications are built on.
  Every slice lands here first.
- **OS image, in parallel.** Treble/GSI and Halium bring-up, tested on emulators
  and on hardware that can take it. It is never a precondition for the
  application layer, and the application layer never assumes it.
