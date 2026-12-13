import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXEC_PATH = ROOT / "board/momo/rootfs-overlay/usr/bin/momo-exec"

spec = importlib.util.spec_from_loader("momo_exec", importlib.machinery.SourceFileLoader("momo_exec", str(EXEC_PATH)))
momo_exec = importlib.util.module_from_spec(spec)
spec.loader.exec_module(momo_exec)

BASE_ARGV = [
    "--profile", "momo-fs-read",
    "--namespaces", "user,pid,mnt,ipc,uts,net",
    "--deny-syscalls", "mount,ptrace,socket,fork",
    "--timeout-seconds", "5",
    "--memory-mb", "64",
    "--max-processes", "4",
    "--idempotency-key", "k" * 64,
    "--operation", "fs.read",
    "--arguments-sha256", "d" * 64,
    "--namespace-inodes", "user=11,pid=12,mnt=13,ipc=14,uts=15,net=16",
    "--read-only-root",
    "--", "fs.read", "--arg-path", "docs/SRS.md",
]
# The supervisor's own inodes, distinct from this process's.
GOOD_NS = {name: 100 + index for index, name in enumerate(momo_exec.NS_ENTRIES)}


def config(**overrides):
    parsed = momo_exec.parse_args(BASE_ARGV)
    parsed.update(overrides)
    return parsed


class ArgumentParsingTests(unittest.TestCase):
    def test_full_command_parses(self):
        parsed = momo_exec.parse_args(BASE_ARGV)
        self.assertEqual(parsed["profile"], "momo-fs-read")
        self.assertEqual(parsed["operation"], "fs.read")
        self.assertEqual(parsed["arguments"], {"path": "docs/SRS.md"})
        self.assertTrue(parsed["read_only_root"])
        self.assertEqual(parsed["timeout"], 5)

    def test_unknown_option_is_rejected(self):
        with self.assertRaises(ValueError):
            momo_exec.parse_args(BASE_ARGV + ["--extra", "x"])

    def test_shell_style_operation_is_rejected(self):
        argv = list(BASE_ARGV)
        argv[argv.index("fs.read")] = "sh -c 'id'"
        with self.assertRaises(ValueError):
            momo_exec.parse_args(argv)

    def test_missing_required_flag_is_rejected(self):
        for flag in ("--profile", "--idempotency-key", "--arguments-sha256"):
            argv = list(BASE_ARGV)
            index = argv.index(flag)
            del argv[index:index + 2]
            with self.subTest(flag=flag):
                with self.assertRaises(ValueError):
                    momo_exec.parse_args(argv)

    def test_operation_mismatch_is_rejected(self):
        argv = list(BASE_ARGV)
        argv[argv.index("--", 5) + 1] = "fs.list"
        with self.assertRaises(ValueError):
            momo_exec.parse_args(argv)

    def test_unknown_namespace_is_rejected(self):
        argv = list(BASE_ARGV)
        argv[argv.index("--namespaces") + 1] = "user,cgroup"
        with self.assertRaises(ValueError):
            momo_exec.parse_args(argv)


class PreflightTests(unittest.TestCase):
    def test_root_is_refused(self):
        with self.assertRaises(momo_exec.Refused):
            momo_exec.preflight(config(), uid=0, namespaces=GOOD_NS, seccomp_available=True)

    def test_missing_seccomp_is_refused(self):
        with self.assertRaises(momo_exec.Refused):
            momo_exec.preflight(config(), uid=1000, namespaces=GOOD_NS, seccomp_available=False)

    def test_every_missing_namespace_is_refused(self):
        for entry in momo_exec.NS_ENTRIES:
            namespaces = dict(GOOD_NS)
            namespaces[entry] = 0
            with self.subTest(namespace=entry):
                with self.assertRaises(momo_exec.Refused):
                    momo_exec.preflight(config(), uid=1000, namespaces=namespaces, seccomp_available=True)

    def test_missing_supervisor_evidence_is_refused(self):
        argv = [item for item in BASE_ARGV]
        index = argv.index("--namespace-inodes")
        del argv[index:index + 2]
        with self.assertRaises(momo_exec.Refused):
            momo_exec.preflight(momo_exec.parse_args(argv), uid=1000,
                                namespaces=GOOD_NS, seccomp_available=True)

    def test_read_only_profile_cannot_declare_writable_paths(self):
        with self.assertRaises(momo_exec.Refused):
            momo_exec.preflight(config(writable=["/tmp/work"]), uid=1000, namespaces=GOOD_NS, seccomp_available=True)

    def test_relative_or_dirty_writable_path_is_refused(self):
        for path in ("work", "/tmp/../etc"):
            with self.subTest(path=path):
                with self.assertRaises(momo_exec.Refused):
                    momo_exec.preflight(config(read_only_root=False, writable=[path]),
                                        uid=1000, namespaces=GOOD_NS, seccomp_available=True)


class ContainmentTests(unittest.TestCase):
    def test_absolute_and_traversal_paths_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "ok.txt").write_text("data", encoding="utf-8")
            for value in ("/etc/passwd", "../etc/passwd", "a/../../b"):
                with self.subTest(path=value):
                    with self.assertRaises(momo_exec.Refused):
                        momo_exec.resolve_within(root, value)

    def test_symlink_out_of_the_workspace_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "link").symlink_to("/etc/passwd")
            with self.assertRaises(momo_exec.Refused):
                momo_exec.resolve_within(root, "link")

    def test_read_is_bounded_and_hashed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "f.txt").write_text("hello world", encoding="utf-8")
            result = momo_exec.run_operation(config(arguments={"path": "f.txt", "max_bytes": "5"}), root)
            self.assertEqual(result["bytes"], 5)
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["sha256"]), 64)

    def test_listing_is_sorted_and_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("b.txt", "a.txt", "c.txt"):
                (root / name).write_text("x", encoding="utf-8")
            result = momo_exec.run_operation(config(operation="fs.list", arguments={"path": ".", "limit": "2"}), root)
            self.assertEqual(result["entries"], ["a.txt", "b.txt"])

    def test_unknown_operation_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(momo_exec.Refused):
                momo_exec.run_operation(config(operation="fs.write", arguments={"path": "x"}), Path(directory))

    def test_sys_info_does_not_touch_the_workspace(self):
        result = momo_exec.run_operation(config(operation="sys.info", arguments={}), Path("/nonexistent"))
        self.assertTrue(result["ok"])
        self.assertIn("architecture", result)


if __name__ == "__main__":
    unittest.main()
