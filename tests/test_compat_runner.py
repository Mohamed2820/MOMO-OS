"""The runner runs nothing in a test: the gates refuse, and the executor is a fake."""
from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from intelligence.compat.config import ContainerSpec
from intelligence.compat.image import MIN_IMAGE_BYTES, ImagePlan
from intelligence.compat.probe import Facts, inspect
from intelligence.compat.runner import ContainerRunner, Result, RunnerError

READY = inspect(Facts(filesystems="nodev\tbinderfs\n", misc="1 binder\n2 ashmem\n",
                      cgroup_entries=("cgroup.controllers",), loop_control=True,
                      lxc="/usr/bin/lxc-start", wayland="wayland-0"))
NOTHING = inspect(Facts())
PAYLOAD = b"i" * MIN_IMAGE_BYTES
PLAN = ImagePlan(url="https://example.com/android.img",
                 sha256=hashlib.sha256(PAYLOAD).hexdigest(), bytes=len(PAYLOAD))


class FakeExecutor:
    def __init__(self, results: list[Result] | None = None) -> None:
        self.calls: list[tuple[list[str], float]] = []
        self.results = results or []

    def run(self, argv, timeout):
        self.calls.append((list(argv), timeout))
        if self.results:
            return self.results.pop(0)
        return Result(argv=tuple(argv), code=0)


class RunnerGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.image = Path(self._temp.name) / "android.img"
        self.image.write_bytes(PAYLOAD)
        self.executor = FakeExecutor()
        self.runner = ContainerRunner(executor=self.executor)

    def test_the_layer_being_off_refuses_before_anything_runs(self) -> None:
        with self.assertRaises(RunnerError) as caught:
            self.runner.start(ContainerSpec(), READY, image=self.image)
        self.assertIn("مقفول", str(caught.exception))
        self.assertEqual(self.executor.calls, [])

    def test_a_kernel_missing_a_piece_refuses(self) -> None:
        spec = ContainerSpec(android_enabled=True, image="/x")
        with self.assertRaises(RunnerError) as caught:
            self.runner.start(spec, NOTHING, image=self.image)
        self.assertIn("binderfs", str(caught.exception))
        self.assertEqual(self.executor.calls, [])

    def test_no_image_refuses(self) -> None:
        spec = ContainerSpec(android_enabled=True, image="/x")
        with self.assertRaises(RunnerError) as caught:
            self.runner.start(spec, READY)
        self.assertIn("مفيش صورة", str(caught.exception))
        self.assertEqual(self.executor.calls, [])

    def test_a_missing_image_file_refuses(self) -> None:
        spec = ContainerSpec(android_enabled=True, image="/x")
        with self.assertRaises(RunnerError):
            self.runner.start(spec, READY, image=self.image.parent / "nothing.img")
        self.assertEqual(self.executor.calls, [])

    def test_an_image_that_does_not_match_its_plan_refuses(self) -> None:
        other = ImagePlan(url=PLAN.url, sha256="0" * 64, bytes=len(PAYLOAD))
        spec = ContainerSpec(android_enabled=True, image="/x")
        with self.assertRaises(RunnerError) as caught:
            self.runner.start(spec, READY, image=self.image, plan=other)
        self.assertIn("مطابقة", str(caught.exception))
        self.assertEqual(self.executor.calls, [])

    def test_everything_in_place_runs_create_then_start(self) -> None:
        spec = ContainerSpec(android_enabled=True, image="/x")
        results = self.runner.start(spec, READY, image=self.image, plan=PLAN)
        self.assertEqual([item.argv for item in results],
                         [("lxc-create", "-n", "momo-android", "-t", "none"),
                          ("lxc-start", "-n", "momo-android")])
        self.assertTrue(all(item.ok for item in results))

    def test_a_failed_create_stops_before_start(self) -> None:
        self.executor.results = [Result(argv=("lxc-create",), code=1, output="no image")]
        spec = ContainerSpec(android_enabled=True, image="/x")
        results = self.runner.start(spec, READY, image=self.image, plan=PLAN)
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].ok)
        self.assertEqual(len(self.executor.calls), 1)

    def test_a_timeout_is_reported_not_raised(self) -> None:
        self.executor.results = [Result(argv=("lxc-create",), code=-1, timed_out=True)]
        spec = ContainerSpec(android_enabled=True, image="/x")
        results = self.runner.start(spec, READY, image=self.image, plan=PLAN)
        self.assertTrue(results[0].timed_out)
        self.assertFalse(results[0].ok)

    def test_stop_asks_for_the_container_by_name(self) -> None:
        result = self.runner.stop(ContainerSpec(name="momo-android"))
        self.assertTrue(result.ok)
        self.assertEqual(self.executor.calls[0][0], ["lxc-stop", "-n", "momo-android"])


class ProcessExecutorTests(unittest.TestCase):
    def test_argv_is_run_without_a_shell_and_the_code_comes_back(self) -> None:
        from intelligence.compat.runner import ProcessExecutor

        result = ProcessExecutor().run(["sh", "-c", "exit 3"], 10)
        self.assertEqual(result.code, 3)
        self.assertFalse(result.ok)

    def test_a_timeout_is_a_result_not_an_exception(self) -> None:
        from intelligence.compat.runner import ProcessExecutor

        result = ProcessExecutor().run(["sleep", "5"], 0.2)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)

    def test_output_is_bounded(self) -> None:
        from intelligence.compat.runner import MAX_OUTPUT, ProcessExecutor

        result = ProcessExecutor().run(["sh", "-c", "printf 'x%.0s' $(seq 1 9000)"], 20)
        self.assertLessEqual(len(result.output), MAX_OUTPUT)


if __name__ == "__main__":
    unittest.main()
