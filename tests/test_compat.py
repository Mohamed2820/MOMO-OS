"""The compatibility layer answers honestly, and starts nothing."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from intelligence.compat import config, probe
from intelligence.compat.config import ContainerError, ContainerSpec, check, render, start_plan
from intelligence.compat.probe import Facts, inspect, read_facts

READY = Facts(filesystems="nodev\tbinderfs\n", misc="1 binder\n2 ashmem\n",
              cgroup_entries=("cgroup.controllers", "memory"), loop_control=True,
              lxc="/usr/bin/lxc-start", wayland="wayland-0")


class ProbeTests(unittest.TestCase):
    def test_a_host_with_nothing_reports_everything_missing(self) -> None:
        verdict = inspect(Facts())
        self.assertFalse(verdict.ready)
        self.assertEqual(verdict.missing, probe.REQUIRED)

    def test_a_ready_host_reports_ready(self) -> None:
        verdict = inspect(READY)
        self.assertTrue(verdict.ready)
        self.assertEqual(verdict.missing, ())

    def test_binder_counts_from_either_the_module_or_the_filesystem_list(self) -> None:
        self.assertTrue(inspect(Facts(misc="1 binder\n")).binderfs)
        self.assertTrue(inspect(Facts(filesystems="nodev\tbinderfs\n")).binderfs)

    def test_cgroups_are_recognised_in_both_layouts(self) -> None:
        v2 = Facts(cgroup_entries=("cgroup.controllers", "cgroup.subtree_control"))
        v1 = Facts(cgroup_entries=("memory", "cpu", "devices"))
        self.assertTrue(inspect(v2).cgroups)
        self.assertTrue(inspect(v1).cgroups)
        self.assertFalse(inspect(Facts(cgroup_entries=("memory",))).cgroups)

    def test_facts_are_read_from_a_root_that_can_be_faked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "proc").mkdir()
            (root / "proc/filesystems").write_text("nodev\tbinderfs\n", encoding="utf-8")
            (root / "proc/misc").write_text("1 binder\n2 ashmem\n", encoding="utf-8")
            (root / "sys/fs/cgroup").mkdir(parents=True)
            (root / "sys/fs/cgroup/cgroup.controllers").write_text("memory cpu\n", encoding="utf-8")
            (root / "dev").mkdir()
            (root / "dev/loop-control").write_text("", encoding="utf-8")
            facts = read_facts(root)
            self.assertIn("binderfs", facts.filesystems)
            self.assertIn("ashmem", facts.misc)
            self.assertTrue(facts.loop_control)
            self.assertIn("cgroup.controllers", facts.cgroup_entries)

    def test_a_missing_file_counts_as_absent_not_as_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            facts = read_facts(Path(temp))
            self.assertEqual(facts.filesystems, "")
            self.assertFalse(facts.loop_control)
            self.assertEqual(facts.cgroup_entries, ())


class ContainerSpecTests(unittest.TestCase):
    def test_the_layer_is_off_until_the_owner_turns_it_on(self) -> None:
        self.assertFalse(ContainerSpec().android_enabled)

    def test_a_start_is_refused_while_the_layer_is_off(self) -> None:
        with self.assertRaises(ContainerError) as caught:
            start_plan(ContainerSpec(image="/images/android"), inspect(READY))
        self.assertIn("مقفول", str(caught.exception))

    def test_a_start_is_refused_when_the_kernel_is_not_ready(self) -> None:
        spec = ContainerSpec(image="/images/android", android_enabled=True)
        with self.assertRaises(ContainerError) as caught:
            start_plan(spec, inspect(Facts()))
        for name in probe.REQUIRED:
            self.assertIn(name, str(caught.exception))

    def test_a_start_is_refused_without_an_image(self) -> None:
        spec = ContainerSpec(android_enabled=True)
        with self.assertRaises(ContainerError) as caught:
            start_plan(spec, inspect(READY))
        self.assertIn("مفيش صورة", str(caught.exception))

    def test_a_ready_start_returns_the_two_commands_and_runs_nothing(self) -> None:
        spec = ContainerSpec(image="/images/android", android_enabled=True)
        plan = start_plan(spec, inspect(READY))
        self.assertEqual(plan, ["lxc-create -n momo-android -t none",
                                "lxc-start -n momo-android"])

    def test_the_bounds_are_checked(self) -> None:
        for spec, expected in (
            (ContainerSpec(memory_mb=100), "memory"),
            (ContainerSpec(memory_mb=99999), "memory"),
            (ContainerSpec(cpus=0), "cpus"),
            (ContainerSpec(cpus=99), "cpus"),
            (ContainerSpec(network="bridge"), "network"),
            (ContainerSpec(shared_folder="relative"), "shared_folder"),
            (ContainerSpec(name="a/b"), "name"),
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, check(spec))

    def test_a_good_spec_has_no_problems(self) -> None:
        self.assertEqual(check(ContainerSpec()), [])

    def test_the_rendered_configuration_carries_the_walls(self) -> None:
        text = render(ContainerSpec(image="/images/android", memory_mb=1024, cpus=1,
                                    shared_folder="/home/owner/shared"))
        self.assertIn("lxc.cgroup2.memory.max = 1024M", text)
        self.assertIn("lxc.cgroup2.cpu.max = 100000 100000", text)
        self.assertIn("/dev/binderfs", text)
        self.assertIn("ashmem", text)
        self.assertIn("lxc.net.0.type = veth", text)
        self.assertIn("10.0.3.0/24", text)
        self.assertIn("/home/owner/shared shared none bind", text)

    def test_no_shared_folder_means_no_mount_line(self) -> None:
        self.assertNotIn(" shared none bind", render(ContainerSpec(image="/x")))

    def test_a_bad_spec_cannot_be_rendered(self) -> None:
        with self.assertRaises(ContainerError):
            render(ContainerSpec(memory_mb=1))

    def test_nothing_in_this_package_runs_a_command(self) -> None:
        for module in (config, probe):
            source = Path(module.__file__).read_text(encoding="utf-8")
            for forbidden in ("subprocess", "os.system", "os.exec", "popen"):
                self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
