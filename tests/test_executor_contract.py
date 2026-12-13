import json
import unittest

from intelligence.execution.executor_contract import (
    DENIED_APPROVAL_MISMATCH,
    DENIED_APPROVAL_REQUIRED,
    DENIED_EXECUTOR_DISABLED,
    DENIED_INVALID_ARGUMENTS,
    DENIED_PROFILE_UNAVAILABLE,
    DENIED_UNKNOWN_OPERATION,
    PLANNED,
    ContractError,
    ExecutionRequest,
    ExecutorPolicy,
    decision_json,
    idempotency_key,
    plan_execution,
)
from intelligence.execution.operations import (
    DEFAULT_OPERATIONS,
    FieldSpec,
    OperationRegistry,
    OperationSpec,
    default_registry,
)
from intelligence.runtime.momo_runtime import Risk

OPEN_POLICY = ExecutorPolicy(enabled=True, allowed_profiles=frozenset({"momo-fs-read", "momo-sys-info"}))


def request(**overrides):
    payload = {
        "request_id": "req-1",
        "task_id": "task-1",
        "step_id": "step-1",
        "operation_id": "fs.read",
        "arguments": {"path": "docs/SRS.md"},
    }
    payload.update(overrides)
    return ExecutionRequest(**payload)


class ExecutorDisabledTests(unittest.TestCase):
    def test_default_policy_refuses_everything(self):
        decision = plan_execution(default_registry(), request())
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.code, DENIED_EXECUTOR_DISABLED)
        self.assertIsNone(decision.plan)

    def test_disabled_decision_precedes_operation_lookup(self):
        decision = plan_execution(default_registry(), request(operation_id="fs.delete"))
        self.assertEqual(decision.code, DENIED_EXECUTOR_DISABLED)


class ExecutorPlanningTests(unittest.TestCase):
    def setUp(self):
        self.registry = default_registry()

    def test_known_operation_is_planned_without_execution(self):
        decision = plan_execution(self.registry, request(), OPEN_POLICY)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.code, PLANNED)
        self.assertEqual(decision.plan.sandbox_profile, "momo-fs-read")
        self.assertEqual(decision.plan.network, "none")
        self.assertEqual(decision.plan.risk, Risk.R1)
        self.assertEqual(decision.plan.arguments, {"path": "docs/SRS.md"})
        self.assertEqual(
            decision.plan.idempotency_key,
            idempotency_key(request(), decision.plan.digest),
        )

    def test_unknown_operation_is_refused(self):
        decision = plan_execution(self.registry, request(operation_id="fs.delete"), OPEN_POLICY)
        self.assertEqual(decision.code, DENIED_UNKNOWN_OPERATION)

    def test_invalid_arguments_are_refused(self):
        decision = plan_execution(self.registry, request(arguments={"path": "../etc/passwd"}), OPEN_POLICY)
        self.assertEqual(decision.code, DENIED_INVALID_ARGUMENTS)

    def test_missing_sandbox_profile_is_refused(self):
        policy = ExecutorPolicy(enabled=True, allowed_profiles=frozenset({"momo-sys-info"}))
        decision = plan_execution(self.registry, request(), policy)
        self.assertEqual(decision.code, DENIED_PROFILE_UNAVAILABLE)

    def test_high_risk_requires_matching_approval(self):
        registry = OperationRegistry(DEFAULT_OPERATIONS + (
            OperationSpec(
                operation_id="fs.write",
                version=1,
                risk=Risk.R3,
                capabilities=("fs.write",),
                fields=(FieldSpec("path", "path"),),
                timeout_seconds=10,
                max_memory_mb=64,
                max_processes=4,
                sandbox_profile="momo-fs-write",
            ),
        ))
        policy = ExecutorPolicy(enabled=True, allowed_profiles=frozenset({"momo-fs-write"}))
        without = plan_execution(registry, request(operation_id="fs.write", arguments={"path": "a.txt"}), policy)
        self.assertEqual(without.code, DENIED_APPROVAL_REQUIRED)

        wrong = plan_execution(
            registry,
            request(operation_id="fs.write", arguments={"path": "a.txt"}, approval_digest="0" * 64),
            policy,
        )
        self.assertEqual(wrong.code, DENIED_APPROVAL_MISMATCH)

        planned = plan_execution(
            registry,
            request(operation_id="fs.write", arguments={"path": "a.txt"}),
            policy,
        )
        self.assertEqual(planned.code, DENIED_APPROVAL_REQUIRED)
        digest = registry.validate("fs.write", {"path": "a.txt"}).digest
        approved = plan_execution(
            registry,
            request(operation_id="fs.write", arguments={"path": "a.txt"}, approval_digest=digest),
            policy,
        )
        self.assertTrue(approved.allowed)

    def test_decision_json_is_stable_and_plan_scoped(self):
        decision = plan_execution(self.registry, request(), OPEN_POLICY)
        first = decision_json(decision)
        second = decision_json(plan_execution(self.registry, request(), OPEN_POLICY))
        self.assertEqual(first, second)
        payload = json.loads(first)
        self.assertEqual(payload["status"], PLANNED)
        self.assertEqual(payload["plan"]["operation_id"], "fs.read")
        refused = json.loads(decision_json(plan_execution(self.registry, request(), ExecutorPolicy())))
        self.assertNotIn("plan", refused)


class ExecutionRequestValidationTests(unittest.TestCase):
    def test_bad_identifiers_are_refused(self):
        for field, value in (
            ("request_id", ""),
            ("request_id", "has space"),
            ("task_id", "x" * 200),
            ("step_id", "-leading"),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(ContractError):
                    request(**{field: value})

    def test_arguments_must_be_an_object(self):
        with self.assertRaises(ContractError):
            request(arguments=["path"])

    def test_approval_digest_shape_is_enforced(self):
        with self.assertRaises(ContractError):
            request(approval_digest="not-a-digest")

    def test_requested_at_must_be_timezone_aware(self):
        with self.assertRaises(ContractError):
            request(requested_at="2026-12-13T20:00:00")
        self.assertEqual(request(requested_at="2026-12-13T20:00:00+00:00").request_id, "req-1")

    def test_policy_defaults_are_closed(self):
        policy = ExecutorPolicy()
        self.assertFalse(policy.enabled)
        self.assertEqual(policy.allowed_profiles, frozenset())
        self.assertEqual(policy.require_approval_for, frozenset({Risk.R3, Risk.R4}))


if __name__ == "__main__":
    unittest.main()
