"""The device screen reads the device, and opens no connection."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intelligence.ui.device import battery, device_state, interfaces, storage


class DeviceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        (self.root / "one.txt").write_bytes(b"x" * 100)
        (self.root / "sub").mkdir()
        (self.root / "sub" / "two.bin").write_bytes(b"y" * 50)

    def test_the_file_area_is_measured(self) -> None:
        measured = storage(self.root)
        self.assertEqual(measured.files, 2)
        self.assertEqual(measured.used_bytes, 150)
        self.assertGreaterEqual(measured.free_bytes, 0)

    def test_a_symlink_is_not_counted(self) -> None:
        outside = Path(self._temp.name).parent / "outside-device.bin"
        outside.write_bytes(b"z" * 900)
        self.addCleanup(outside.unlink)
        (self.root / "link.bin").symlink_to(outside)
        self.assertEqual(storage(self.root).used_bytes, 150)

    def test_the_walk_is_bounded(self) -> None:
        for index in range(30):
            (self.root / f"file-{index}.bin").write_bytes(b"x")
        measured = storage(self.root, max_entries=10)
        self.assertLessEqual(measured.files, 10)

    def test_a_missing_folder_still_answers(self) -> None:
        measured = storage(self.root / "absent")
        self.assertEqual(measured.used_bytes, 0)
        self.assertEqual(measured.files, 0)

    def test_interfaces_are_read_from_the_kernel_view(self) -> None:
        loopback = Path(self._temp.name) / "net"
        (loopback / "lo").mkdir(parents=True)
        (loopback / "lo" / "operstate").write_text("unknown\n", encoding="utf-8")
        (loopback / "eth0").mkdir()
        (loopback / "eth0" / "operstate").write_text("down\n", encoding="utf-8")
        found = interfaces(loopback)
        self.assertEqual([item.name for item in found], ["eth0", "lo"])
        self.assertTrue(found[1].loopback)
        self.assertFalse(found[0].up)

    def test_no_network_directory_is_an_empty_list(self) -> None:
        self.assertEqual(interfaces(Path(self._temp.name) / "absent"), [])

    def test_a_battery_is_reported_when_the_kernel_has_one(self) -> None:
        supply = Path(self._temp.name) / "power"
        (supply / "BAT0").mkdir(parents=True)
        (supply / "BAT0" / "type").write_text("Battery\n", encoding="utf-8")
        (supply / "BAT0" / "capacity").write_text("87\n", encoding="utf-8")
        (supply / "BAT0" / "status").write_text("Charging\n", encoding="utf-8")
        reported = battery(supply)
        self.assertTrue(reported["present"])
        self.assertEqual(reported["percent"], 87)
        self.assertEqual(reported["status"], "Charging")

    def test_no_battery_is_said_plainly(self) -> None:
        self.assertEqual(battery(Path(self._temp.name) / "absent"), {"present": False})

    def test_the_state_holds_the_three_sections(self) -> None:
        state = device_state(self.root)
        self.assertIn("storage", state)
        self.assertIn("interfaces", state)
        self.assertIn("battery", state)


if __name__ == "__main__":
    unittest.main()
