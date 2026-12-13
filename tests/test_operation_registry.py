import unittest

from intelligence.execution.operations import (
    DEFAULT_OPERATIONS,
    FieldSpec,
    OperationError,
    OperationRegistry,
    OperationSpec,
    call_digest,
    default_registry,
    validate_arguments,
)
from intelligence.runtime.momo_runtime import Risk


class OperationValidationTests(unittest.TestCase):
    def setUp(self):
        self.registry = default_registry()

    def test_default_catalog_is_addressable(self):
        ids = [spec.operation_id for spec in self.registry.operations()]
        self.assertEqual(ids, ["fs.list", "fs.read", "sys.info"])

    def test_unknown_operation_is_refused(self):
        with self.assertRaises(OperationError):
            self.registry.get("fs.delete")

    def test_unknown_argument_is_refused(self):
        with self.assertRaises(OperationError):
            self.registry.validate("fs.read", {"path": "notes.txt", "recursive": True})

    def test_missing_required_argument_is_refused(self):
        with self.assertRaises(OperationError):
            self.registry.validate("fs.read", {})

    def test_absolute_path_is_refused(self):
        for value in ("/etc/passwd", "~/secrets", "..", "a/../../b", "a//b", "a/./b"):
            with self.subTest(path=value):
                with self.assertRaises(OperationError):
                    self.registry.validate("fs.read", {"path": value})

    def test_backslash_and_control_characters_are_refused(self):
        for value in ("a\\b", "a\x00b", "a\nb"):
            with self.subTest(path=value):
                with self.assertRaises(OperationError):
                    self.registry.validate("fs.read", {"path": value})

    def test_integer_field_rejects_boolean_and_string(self):
        for value in (True, "10"):
            with self.subTest(value=value):
                with self.assertRaises(OperationError):
                    self.registry.validate("fs.read", {"path": "a.txt", "max_bytes": value})

    def test_oversized_value_is_refused(self):
        with self.assertRaises(OperationError):
            self.registry.validate("fs.read", {"path": "a" * 300})

    def test_valid_call_is_canonical_and_stable(self):
        first = self.registry.validate("fs.read", {"max_bytes": 100, "path": "docs/SRS.md"})
        second = self.registry.validate("fs.read", {"path": "docs/SRS.md", "max_bytes": 100})
        self.assertEqual(first.arguments, {"path": "docs/SRS.md", "max_bytes": 100})
        self.assertEqual(first.digest, second.digest)
        self.assertEqual(first.sandbox_profile, "momo-fs-read")
        self.assertEqual(first.risk, Risk.R1)

    def test_digest_changes_with_arguments(self):
        first = self.registry.validate("fs.read", {"path": "a.txt"})
        second = self.registry.validate("fs.read", {"path": "b.txt"})
        self.assertNotEqual(first.digest, second.digest)
        self.assertEqual(first.digest, call_digest("fs.read", 1, {"path": "a.txt"}))

    def test_no_default_operation_permits_network(self):
        for spec in DEFAULT_OPERATIONS:
            self.assertEqual(spec.network, "none", spec.operation_id)
            self.assertTrue(spec.sandbox_profile, spec.operation_id)

    def test_no_default_operation_requires_high_risk(self):
        for spec in DEFAULT_OPERATIONS:
            self.assertIn(spec.risk, {Risk.R0, Risk.R1}, spec.operation_id)


class OperationSpecTests(unittest.TestCase):
    def test_operation_id_must_be_namespaced(self):
        with self.assertRaises(OperationError):
            OperationSpec(
                operation_id="fsread", version=1, risk=Risk.R1, capabilities=("fs.read",),
                fields=(), timeout_seconds=1, max_memory_mb=1, max_processes=1,
                sandbox_profile="momo-fs-read",
            )

    def test_duplicate_fields_are_refused(self):
        with self.assertRaises(OperationError):
            OperationSpec(
                operation_id="fs.read", version=1, risk=Risk.R1, capabilities=("fs.read",),
                fields=(FieldSpec("path", "path"), FieldSpec("path", "path")),
                timeout_seconds=1, max_memory_mb=1, max_processes=1,
                sandbox_profile="momo-fs-read",
            )

    def test_network_policy_is_restricted(self):
        with self.assertRaises(OperationError):
            OperationSpec(
                operation_id="net.get", version=1, risk=Risk.R1, capabilities=(),
                fields=(), timeout_seconds=1, max_memory_mb=1, max_processes=1,
                network="any", sandbox_profile="momo-net",
            )

    def test_registry_refuses_duplicate_registration(self):
        registry = OperationRegistry(DEFAULT_OPERATIONS)
        with self.assertRaises(OperationError):
            registry.register(DEFAULT_OPERATIONS[0])

    def test_validate_arguments_accepts_optional_field_omission(self):
        spec = default_registry().get("fs.list")
        self.assertEqual(validate_arguments(spec, {"path": "docs"}), {"path": "docs"})


if __name__ == "__main__":
    unittest.main()
