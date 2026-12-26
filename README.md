# MOMO OS

**العربية: [README.ar.md](README.ar.md)**

A Linux-based operating system for phones, built around an AI agent that runs the
device under your approval. Not a layer on top of Android: MOMO OS aims to be the
system itself, on ordinary phones, with the permissions and the hardware access
that a phone OS owes the person holding it.

> **Where it stands (26 December 2026).** The system runs today as a real Linux
> system: a Buildroot image that boots in QEMU, an Arabic right-to-left shell with
> seventeen screens, an agent runtime with a permission broker, and an execution
> sandbox that refuses to run a tool when the kernel cannot enforce its limits.
> 821 tests pass. **It does not install on a phone yet:** no ROM, no supported
> device model, and Android applications need a rooted device before the
> compatibility layer can start. Nothing here is a release.

## What works today

**A real interface, in Arabic, right to left.** Seventeen screens served by a
standard-library HTTP server bound to loopback: home and search, files, clock,
terminal, mail, calendar, contacts, notes, calculator, camera, gallery and audio,
music, browser, settings, notifications, the APK installer and an Android status
screen. Thirteen of them are in the launcher; mail, gallery and notifications are
reached from where they belong.
The screens are server-rendered HTML with small scripts; there is no build step
and no framework to install.

**An agent runtime that can be held to account.** A persistent task store and
state machine, a task coordinator, an orchestrator, a model router (bring your own
provider and key; Groq's `openai/gpt-oss-120b` is the default), a persistent
permission broker, and approval-gated execution with a step journal: every planned
step is recorded with the digest of the approval that allowed it.

**An execution sandbox with nothing weaker behind it.** A tool call runs as one
typed operation, never a shell string. The worker starts inside its own user, pid,
mount, network, ipc and uts namespaces, applies a seccomp deny-list, and is placed
in a cgroup v2 with a memory ceiling and a process ceiling. If the host cannot
enforce any of those, the operation is refused rather than run unmeasured. The
adversarial matrix that proves it runs the attacks for real: a fork bomb, a
socket, a privilege escalation, a write outside the workspace, a read of
`/etc/passwd`, and a run that outlives its deadline.

**System services that do not trust their callers.** IPC between MOMO services
identifies the caller from the kernel's `SO_PEERCRED` on a Unix socket, not from a
claim in the message. Mail passwords are sealed with a device key, never stored as
text. Signing keys live in a vault, never in the repository.

**A bootable image.** `board/momo/` carries the Buildroot board files and the root
filesystem overlay: `momoctl`, `momo-task`, `momo-device`, `momo-permissions` and
the bundled runtime, with a readiness check on first boot. See
[docs/BOOTABLE_IMAGE.md](docs/BOOTABLE_IMAGE.md) for the x86_64 target and the
current state of each image.

**Android compatibility, off by default.** The Waydroid-based layer downloads and
verifies an official Google-free image only with explicit consent, unpacks it, and
stops before starting anything: four gates stand between a request and a command.
Starting Android applications is the one step that needs a real rooted device, so
it is documented as blocked rather than faked.

## What is missing

- **A phone image.** No device model is supported. Each port needs a device
  profile, a boot chain, kernel and vendor support, and a hardware test matrix;
  [docs/DEVICE_COMPATIBILITY.md](docs/DEVICE_COMPATIBILITY.md) is the gate, and
  [docs/PLATFORM_SUPPORT_MATRIX.md](docs/PLATFORM_SUPPORT_MATRIX.md) is the honest
  list of what has evidence behind it.
- **Running Android apps end to end**, which needs a rooted device for the
  container to start.
- **A release.** The signing pipeline and key handling exist; no public build is
  declared, and the license decision is still open (see below).

## Run it

MOMO OS needs Python 3.10 or newer. The interface, the runtime and the tests use
only the standard library plus the two packages in `requirements-dev.txt`.

```bash
git clone https://github.com/Mohamed2820/MOMO-OS.git
cd MOMO-OS
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt

# The interface: prints a 127.0.0.1 URL and serves it until you stop it.
python3 -m intelligence.ui
```

The interface binds to loopback only. There is no flag to expose it: it is the
screen of the device you are holding.

## Test it

```bash
python3 -m unittest discover -s tests -v     # or: python3 -m pytest -q
```

Most tests run anywhere. Two groups need something from the host, and they say so
instead of passing quietly:

- The **execution sandbox** tests need `unshare`, `bwrap` and `busybox`, and an
  unprivileged user namespace. They also need util-linux 2.38 or newer, or
  `tests/sandbox_userns.py` writes the uid map for older hosts.
- The **cgroup** tests need a delegated cgroup v2 subtree that this process may
  create children in (`MOMO_CGROUP_ROOT`, or `/sys/fs/cgroup/momo`).

On a host without those, run the suite with `MOMO_ALLOW_SKIP=1` to skip those
groups loudly, or run the two CI jobs that provide them
(`.github/workflows/validation.yml`: `validate` and `adversarial-sandbox`). The
`adversarial-sandbox` job runs the same tests with no skip allowed, because a
security test that can quietly disappear is not a security test.

## Build an image

The Buildroot targets build in CI (`.github/workflows/momo-x86_64-image.yml` and
`momo-aarch64-image.yml`) and boot under QEMU with the MOMO readiness marker.
Locally, `tools/sync_overlay.py --write` regenerates the runtime mirror that the
image bundles. [docs/CLOUD_BUILD.md](docs/CLOUD_BUILD.md) has the pipeline, and
[docs/BOOTABLE_IMAGE.md](docs/BOOTABLE_IMAGE.md) the target details.

## Repository map

| Path | What is in it |
|---|---|
| `intelligence/` | Runtime, orchestrator, agent autonomy, providers, execution sandbox, terminal, mail, Android compatibility, the UI |
| `board/momo/` | Buildroot board files, rootfs overlay, init scripts, the system binaries |
| `platform_adapters/` | Adapter contracts shared by the Android-compatible and Linux tracks |
| `manifests/` | Upstream manifests, the device profile schema and pinned dependency records |
| `security/` | Capability schemas and permission policies |
| `docs/` | Vision, architecture, security model, device research, roadmap, engineering status |
| `tests/` | Unit, integration, adversarial sandbox and repository validation |
| `tools/` | Repository tooling: overlay sync, device profile validation, release signing |

## Documentation

Start with [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md), then:

- [Vision](docs/VISION.md) · [Architecture](docs/ARCHITECTURE.md) · [Roadmap](docs/ROADMAP.md)
- [Engineering status](docs/ENGINEERING_STATUS.md) — what is actually done, dated
- [Linux executor isolation](docs/LINUX_EXECUTION_SANDBOX.md) — the sandbox in full
- [Tool and permission model](docs/TOOL_AND_PERMISSION_MODEL.md)
- [AI runtime](docs/AI_RUNTIME.md) · [Agent methodology](docs/AGENT_METHODOLOGY.md)
- [Android compatibility](docs/ANDROID_COMPAT.md) · [Universal platform strategy](docs/UNIVERSAL_PLATFORM_STRATEGY.md)
- [Test strategy](docs/TEST_STRATEGY.md) · [Contributing](docs/CONTRIBUTING.md)

## How the work is done

**Reuse → Integrate → Modify → Extend → Verify.** Upstream projects are tracked
through manifests at pinned revisions, forked only where MOMO needs sustained
changes, and recorded with provenance, license and patches. Public visibility is
not permission to ignore a license obligation.

Security rules the project holds itself to:

- Agents get explicit, least-privilege tools; a tool call is a typed operation,
  never a command string.
- Sensitive or destructive actions need a human approval, and the approval is
  bound to the exact arguments by digest.
- Privileged actions are auditable.
- No API key, signing key, password or token is committed. `.env.decoy` and the
  files under `config/backup/` are canary traps, not secrets.
- Model output is never evidence that an operation succeeded.

## License

The license decision is open. `LICENSE` currently carries the MIT text;
[docs/LICENSING.md](docs/LICENSING.md) records the licensing policy and the
third-party obligations, and the maintainer's decision is what settles it.
Third-party components keep their own licenses.
