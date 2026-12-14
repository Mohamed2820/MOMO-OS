# Release, Update and Recovery Policy

Status: release requirements; no installable production image is currently declared.

## Release channels
- nightly: CI artifacts for developers, not daily-use devices.
- alpha: limited hardware validation with explicit risks.
- beta: feature-complete candidate with regression and recovery tests.
- stable: signed release, supported device matrix, security response process and rollback path.

## Artifact provenance
Every release records source commit, build manifest, toolchain, device profile, build logs, test results, SBOM, licenses, signing identity, checksums and support tier. Reproducible builds are preferred and deviations are documented.

## Update requirements
- Signed update metadata and artifact verification.
- Staged rollout with health checks.
- Atomic/A-B update or platform-native safe update strategy where supported.
- Battery, storage and network preconditions.
- User-visible changelog and permissions changes.
- Rollback/recovery plan validated per device.
- Security updates tracked against upstream Android/Linux advisories.

## Stop-ship conditions
No stable release if boot recovery is untested, signature verification fails, data migration is destructive without recovery, critical vulnerabilities remain, device feature claims lack evidence, or OTA rollback is broken.

## Recovery
Publish exact device/SKU recovery instructions, stock firmware source, required tools, data-loss warnings and verified restore test results. Never provide generic flashing instructions as though partition layouts are interchangeable.

## Release signing

A release artifact is signed with the MOMO-OS keystore, and neither the key nor
its password is ever in this repository, in a build log, or on a command line.

- The keystore file lives outside the working tree, mode 0600, for example
  `/home/sandbox/.momo/keys/momo-release.p12`. It is PKCS12 so `apksigner`
  accepts it directly.
- Its password lives in the vault as the login `momo-os-release-keystore`. The
  vault has no file storage, so the key file itself is not stored there: what
  the vault holds is the secret that opens it.
- At build time the password is materialised into a 0600 file for the length of
  one build, and the build deletes it afterwards. Using the item from the
  sandbox needs the owner's approval once, given through the vault's own link.

`tools/sign_android_release.py` is the only supported way to sign:

```
MOMO_KEYSTORE=/home/sandbox/.momo/keys/momo-release.p12 \
MOMO_KEYSTORE_PASSWORD_FILE=/home/sandbox/.momo/run/ks.pass \
python3 tools/sign_android_release.py --apk out/momo.apk --out out/momo-signed.apk
```

It refuses to run when either variable is missing, when the keystore or the
password file sits inside the repository, when the password file is readable by
anyone else, or when the keystore does not open with the supplied password. It
prints the certificate's SHA256 fingerprint and the artifact path, nothing else,
so the fingerprint can be recorded in the release notes without exposing the
key. `--fingerprint-only` proves the keystore opens without signing anything.

The tests in `tests/test_release_signing.py` exercise every refusal and open a
throwaway keystore with a throwaway password, so the checks are proven without
the release key ever being present.
