# Contributing to MOMO OS

## Before contributing
Read the vision, architecture, security model, upstream policy, licensing policy, and device feasibility gate.

## Workflow
1. Create a focused branch.
2. Keep changes small and explain the motivation.
3. Include tests or a validation plan.
4. Update docs when behavior, architecture, dependencies, or security assumptions change.
5. Never commit credentials, signing keys, private user data, or vendor blobs without a license review.
6. Open a pull request with risks, compatibility notes, and evidence.

## Local checks
Run these before opening a pull request; CI runs the same commands.

```bash
python3 -m pip install -r requirements-dev.txt ruff
python3 -m ruff check .              # lint
python3 tools/sync_overlay.py --write # generate the Buildroot mirror
python3 -m unittest discover -s tests -v
```

The runtime mirror inside `board/momo/rootfs-overlay/` is generated, not committed:
`tools/sync_overlay.py --write` (CI and the image workflows run it) recreates it from
`intelligence/`, so there is only ever one copy of the runtime source.

## Code standards
- Prefer typed interfaces and explicit error handling.
- Validate untrusted inputs.
- Use least privilege.
- Log security-relevant events without leaking secrets.
- Avoid silent destructive behavior.
- Document assumptions and unsupported cases.

## Review requirements
Changes to privileged services, permissions, SELinux, boot, recovery, signing, or device flashing require security and device-owner review before merge.
