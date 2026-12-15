"""The Waydroid images are pinned, checked and unpacked. Nothing is claimed to run."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from intelligence.compat.config import ContainerSpec
from intelligence.compat.image import ImageError
from intelligence.compat.probe import Facts, inspect
from intelligence.compat.waydroid import (
    INDEX_SYSTEM,
    PINNED,
    Part,
    WaydroidError,
    assemble_plan,
    assemble_unprivileged,
    config_text,
    install,
    newest,
    part,
    unpack,
    verify_against_index,
)

READY = inspect(Facts(filesystems="nodev\tbinderfs\n", misc="1 binder\n2 ashmem\n",
                      cgroup_entries=("cgroup.controllers",), loop_control=True,
                      lxc="/usr/bin/lxc-start", wayland="wayland-0"))


def archive(inner: str, payload: bytes, extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr(inner, payload)
        for name, body in (extra or {}).items():
            bundle.writestr(name, body)
    return buffer.getvalue()


class PinTests(unittest.TestCase):
    def test_the_manifest_holds_both_parts_with_a_full_digest(self) -> None:
        kinds = [item.kind for item in PINNED]
        self.assertEqual(kinds, ["system", "vendor"])
        for item in PINNED:
            with self.subTest(kind=item.kind):
                self.assertEqual(len(item.sha256), 64)
                self.assertTrue(item.filename.endswith(".zip"))
                self.assertTrue(item.url.startswith("https://"))
                self.assertTrue(item.index.startswith("https://ota.waydro.id/"))
                self.assertGreater(item.bytes, 0)
                self.assertGreater(item.inner_bytes, item.bytes)

    def test_a_part_is_found_by_kind_and_an_unknown_one_is_refused(self) -> None:
        self.assertEqual(part("vendor").inner, "vendor.img")
        with self.assertRaises(WaydroidError):
            part("boot")

    def test_the_pin_carries_the_datetime_it_was_taken_from(self) -> None:
        for item in PINNED:
            with self.subTest(kind=item.kind):
                self.assertGreater(item.published, 0)
                self.assertEqual(item.as_json()["published"], item.published)

    def test_the_newest_entry_is_chosen_by_datetime_not_by_position(self) -> None:
        # Newest in the middle, and the array in no useful order: position must not
        # decide which build is pinned.
        entries = {"response": [{"datetime": 100, "filename": "old.zip"},
                                {"datetime": 900, "filename": "newest.zip"},
                                {"datetime": 500, "filename": "middle.zip"}]}
        entry, moment = newest(io.BytesIO(json.dumps(entries).encode()))
        self.assertEqual(entry["filename"], "newest.zip")
        self.assertEqual(moment, 900)

    def test_a_reversed_index_still_yields_the_newest(self) -> None:
        entries = {"response": [{"datetime": 900, "filename": "newest.zip"},
                                {"datetime": 500, "filename": "middle.zip"},
                                {"datetime": 100, "filename": "old.zip"}]}
        self.assertEqual(newest(io.BytesIO(json.dumps(entries).encode()))[0]["filename"],
                         "newest.zip")

    def test_an_index_without_a_usable_datetime_is_refused(self) -> None:
        for body in ({"response": []}, {"response": [{"filename": "x"}]}, {"response": 5}):
            with self.subTest(body=body), self.assertRaises(WaydroidError):
                newest(io.BytesIO(json.dumps(body).encode()))

    def test_a_pin_is_checked_against_the_official_index(self) -> None:
        item = PINNED[1]
        index = {"response": [{"filename": item.filename, "size": item.bytes,
                               "id": item.sha256}]}
        opener = lambda url: io.BytesIO(json.dumps(index).encode())  # noqa: E731
        self.assertTrue(verify_against_index(item, opener))

    def test_a_pin_the_channel_does_not_publish_is_reported(self) -> None:
        item = PINNED[1]
        index = {"response": [{"filename": item.filename, "size": item.bytes + 1,
                               "id": item.sha256}]}
        opener = lambda url: io.BytesIO(json.dumps(index).encode())  # noqa: E731
        self.assertFalse(verify_against_index(item, opener))
        other = {"response": [{"filename": "something-else.zip", "size": item.bytes,
                               "id": item.sha256}]}
        self.assertFalse(verify_against_index(
            item, lambda url: io.BytesIO(json.dumps(other).encode())))

    def test_an_unreadable_index_is_an_error_not_a_pass(self) -> None:
        with self.assertRaises(WaydroidError):
            verify_against_index(PINNED[0], lambda url: io.BytesIO(b"not json"))
        with self.assertRaises(WaydroidError):
            verify_against_index(PINNED[0], lambda url: io.BytesIO(b'{"response": 3}'))


class UnpackTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.item = Part(kind="system", filename="pinned.zip", bytes=10, sha256="a" * 64,
                         index=INDEX_SYSTEM, url="https://example.com/pinned.zip",
                         inner="system.img", inner_bytes=32)

    def write(self, payload: bytes, extra: dict[str, bytes] | None = None,
              name: str = "pinned.zip") -> Path:
        path = self.root / name
        path.write_bytes(archive(self.item.inner, payload, extra))
        return path

    def test_the_image_comes_out_privately_with_the_right_size(self) -> None:
        path = self.write(b"s" * 32)
        target = unpack(self.item, path, self.root / "images")
        self.assertEqual(target.name, "system.img")
        self.assertEqual(target.stat().st_size, 32)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / "images").stat().st_mode & 0o777, 0o700)

    def test_an_archive_without_the_image_is_refused(self) -> None:
        path = self.root / "wrong.zip"
        path.write_bytes(archive("other.img", b"s" * 32))
        with self.assertRaises(WaydroidError) as caught:
            unpack(self.item, path, self.root / "images")
        self.assertIn("system.img", str(caught.exception))

    def test_an_image_of_the_wrong_size_is_refused(self) -> None:
        path = self.write(b"s" * 8)
        with self.assertRaises(WaydroidError) as caught:
            unpack(self.item, path, self.root / "images")
        self.assertIn("حجم", str(caught.exception))
        self.assertEqual(list((self.root / "images").iterdir()) if (self.root / "images").exists() else [], [])

    def test_other_members_are_never_written(self) -> None:
        path = self.write(b"s" * 32, extra={"../../evil.sh": b"rm -rf /"})
        unpack(self.item, path, self.root / "images")
        self.assertFalse((self.root / "evil.sh").exists())
        self.assertEqual([item.name for item in (self.root / "images").iterdir()], ["system.img"])

    def test_a_broken_archive_is_refused(self) -> None:
        path = self.root / "broken.zip"
        path.write_bytes(b"not a zip")
        with self.assertRaises(WaydroidError) as caught:
            unpack(self.item, path, self.root / "images")
        self.assertIn("تالف", str(caught.exception))

    def test_a_missing_archive_is_refused(self) -> None:
        with self.assertRaises(WaydroidError):
            unpack(self.item, self.root / "nothing.zip", self.root / "images")


class ConfigTests(unittest.TestCase):
    def test_the_config_names_the_images_and_the_rootfs(self) -> None:
        text = config_text(Path("/i/system.img"), Path("/i/vendor.img"))
        self.assertIn("system_path = /i/system.img", text)
        self.assertIn("vendor_path = /i/vendor.img", text)
        self.assertIn("rootfs = /var/lib/waydroid/rootfs", text)

    def test_without_a_supported_gpu_the_config_says_software(self) -> None:
        text = config_text(Path("/i/system.img"), Path("/i/vendor.img"), gpu=False)
        self.assertIn("ro.hardware.egl=swiftshader", text)
        self.assertIn("ro.hardware.gralloc=default", text)

    def test_with_a_gpu_the_fallback_is_not_written(self) -> None:
        text = config_text(Path("/i/system.img"), Path("/i/vendor.img"), gpu=True)
        self.assertNotIn("swiftshader", text)

    def test_the_assembly_is_a_plan_of_commands_and_runs_nothing(self) -> None:
        plan = assemble_plan(Path("/i/system.img"), Path("/i/vendor.img"))
        self.assertTrue(any(line.startswith("mount -o loop,ro /i/system.img") for line in plan))
        self.assertEqual(sum(1 for line in plan if line.startswith("umount")), 2)


def make_image(path: Path, marker: str) -> None:
    """A tiny real ext4 image with one file in it, built with the host's own tools."""
    subprocess.run(["dd", "if=/dev/zero", "of=" + str(path), "bs=1M", "count=16"],
                   check=True, capture_output=True)
    subprocess.run(["mkfs.ext4", "-q", "-F", str(path)], check=True, capture_output=True)
    seed = path.parent / (marker + ".seed")
    seed.write_text(marker, encoding="utf-8")
    subprocess.run(["debugfs", "-w", "-R", "write " + str(seed) + " /" + marker + ".txt",
                    str(path)], check=True, capture_output=True)


@unittest.skipUnless(shutil.which("mkfs.ext4") and shutil.which("debugfs"),
                     "this host has no e2fsprogs to build and read a test image")
class UnprivilegedAssemblyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.system = self.root / "system.img"
        self.vendor = self.root / "vendor.img"
        make_image(self.system, "system-marker")
        make_image(self.vendor, "vendor-marker")

    def test_both_images_are_read_into_one_private_rootfs(self) -> None:
        result = assemble_unprivileged(self.system, self.vendor, self.root / "rootfs")
        tree = self.root / "rootfs"
        self.assertTrue((tree / "system-marker.txt").is_file())
        self.assertTrue((tree / "vendor-marker.txt").is_file())
        self.assertEqual((tree / "system-marker.txt").read_text(encoding="utf-8"),
                         "system-marker")
        self.assertGreaterEqual(result["files"], 2)
        self.assertEqual(tree.stat().st_mode & 0o777, 0o700)

    def test_it_says_ownership_was_not_preserved(self) -> None:
        result = assemble_unprivileged(self.system, self.vendor, self.root / "rootfs")
        self.assertFalse(result["owner_preserved"])
        self.assertIn("مش إقلاع", result["note"])

    def test_a_missing_image_is_refused(self) -> None:
        with self.assertRaises(WaydroidError):
            assemble_unprivileged(self.system, self.root / "nothing.img", self.root / "rootfs")

    def test_a_file_that_is_not_an_image_is_refused(self) -> None:
        fake = self.root / "fake.img"
        fake.write_bytes(b"not ext4 at all")
        with self.assertRaises(WaydroidError):
            assemble_unprivileged(fake, fake, self.root / "rootfs")

    def test_a_host_without_debugfs_says_so(self) -> None:
        import intelligence.compat.waydroid as module
        original = module.shutil.which
        module.shutil.which = lambda name: None
        self.addCleanup(setattr, module.shutil, "which", original)
        with self.assertRaises(WaydroidError) as caught:
            assemble_unprivileged(self.system, self.vendor, self.root / "rootfs")
        self.assertIn("debugfs", str(caught.exception))


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name) / "android"
        self.spec = ContainerSpec(android_enabled=True)
        # The real floor is 64 MB per image; a fixture does not need to allocate it.
        import intelligence.compat.image as image_module
        self.addCleanup(setattr, image_module, "MIN_IMAGE_BYTES",
                        image_module.MIN_IMAGE_BYTES)
        image_module.MIN_IMAGE_BYTES = 1

    def opener_for(self, payloads: dict[str, bytes]):
        def opener(url: str):
            return io.BytesIO(payloads[url])
        return opener

    def test_the_gates_come_before_a_byte_moves(self) -> None:
        with self.assertRaises(WaydroidError) as caught:
            install(self.root, ContainerSpec(), READY)
        self.assertIn("موافقة", str(caught.exception))
        with self.assertRaises(WaydroidError) as caught:
            install(self.root, self.spec, READY)
        self.assertIn("موافقة", str(caught.exception))
        with self.assertRaises(WaydroidError) as caught:
            install(self.root, ContainerSpec(), READY, approved=True)
        self.assertIn("مقفول", str(caught.exception))
        with self.assertRaises(WaydroidError) as caught:
            install(self.root, self.spec, inspect(Facts()), approved=True)
        self.assertIn("binderfs", str(caught.exception))
        self.assertFalse(self.root.exists())

    def test_a_full_install_writes_the_images_and_the_config_and_stops(self) -> None:
        payloads = {}
        for item in PINNED:
            body = archive(item.inner, b"i" * 64)
            payloads[item.url] = body
        # The pinned inner sizes are real; this fixture uses a small one, so the pin
        # is swapped for a test-sized copy of the same shape.
        import intelligence.compat.waydroid as module
        small = tuple(
            Part(kind=item.kind, filename=item.filename, bytes=len(payloads[item.url]),
                 sha256=hashlib.sha256(payloads[item.url]).hexdigest(), index=item.index,
                 url=item.url, inner=item.inner, inner_bytes=64)
            for item in PINNED)
        original = module.PINNED
        module.PINNED = small
        self.addCleanup(setattr, module, "PINNED", original)
        result = install(self.root, self.spec, READY, approved=True,
                         opener=self.opener_for(payloads))
        self.assertTrue(Path(result["system"]).is_file())
        self.assertTrue(Path(result["vendor"]).is_file())
        config = Path(result["config"])
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        self.assertIn("swiftshader", config.read_text(encoding="utf-8"))
        self.assertTrue(result["plan"])
        # Nothing beyond the images, the config and the archives exists.
        self.assertFalse((self.root / "rootfs").exists())

    def test_a_download_that_does_not_match_its_hash_stops_everything(self) -> None:
        payloads = {}
        for item in PINNED:
            payloads[item.url] = archive(item.inner, b"i" * 64)
        with self.assertRaises(ImageError):
            install(self.root, self.spec, READY, approved=True, opener=self.opener_for(payloads))
        self.assertFalse((self.root / "images" / "system.img").exists())
        self.assertFalse((self.root / "waydroid.cfg").exists())

    def test_nothing_in_this_module_starts_a_container(self) -> None:
        source = Path(__import__("intelligence.compat.waydroid", fromlist=["x"]).__file__).read_text(
            encoding="utf-8")
        for forbidden in ("os.system", "lxc-start", "waydroid session", "shell=True"):
            self.assertNotIn(forbidden, source)
        # The one process this module runs is debugfs, and nothing else.
        self.assertEqual(source.count("subprocess.run("), 1)
        self.assertIn('"debugfs"', source)


if __name__ == "__main__":
    unittest.main()
