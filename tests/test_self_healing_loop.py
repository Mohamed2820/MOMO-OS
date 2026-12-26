# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The self-healing loop: real service, real log, real repair, real undo.

These tests start an actual process, break its state file so it crashes with a
real traceback, and then let the loop observe, diagnose, repair through the
approval gate and journal what it did. The undo test compares a hash of the
service state before the heal with the same hash after the rollback.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from intelligence.healing import (  # noqa: E402
    HealingError,
    HealingPolicy,
    Outcome,
    ProcessSupervisor,
    ScopeRefusal,
    SelfHealingLoop,
    ServiceProbe,
    ServiceSpec,
)
from intelligence.healing.scope import ScopeGuard  # noqa: E402

SERVICE_SCRIPT = ROOT / "tools" / "heal-demo-service.py"
GOOD_CONFIG = {"greeting": "hello", "revision": 1}
ALLOWED = frozenset({"svc.status", "svc.restart", "svc.state.restore"})


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class HealingTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="momo-heal-test-"))
        self.state = self.root / "demo-web"
        self.state.mkdir(parents=True)
        self.config = self.state / "config.json"
        self.backup = self.state / "config.backup.json"
        self.config.write_text(json.dumps(GOOD_CONFIG), encoding="utf-8")
        self.backup.write_text(json.dumps(GOOD_CONFIG), encoding="utf-8")
        self.port = free_port()
        self.spec = ServiceSpec(
            service_id="demo-web",
            state_dir=str(self.state),
            log_path=str(self.state / "service.log"),
            pid_file=str(self.state / "service.pid"),
            argv=(sys.executable, str(SERVICE_SCRIPT), "--state", str(self.state), "--port", str(self.port)),
            config_path=str(self.config),
            backup_path=str(self.backup),
            health_url=f"http://127.0.0.1:{self.port}/healthz",
        )
        self.supervisor = ProcessSupervisor()
        self.probe = ServiceProbe(self.supervisor)
        self.supervisor.start(self.spec)
        self.assertTrue(self._wait(True), "the test service did not come up")
        self.policy = HealingPolicy(
            services={self.spec.service_id: self.spec},
            allowed_operations={self.spec.service_id: ALLOWED},
            operator="test-operator",
        )
        self.loop = SelfHealingLoop(
            self.policy,
            task_database=str(self.root / "tasks.sqlite3"),
            permission_database=str(self.root / "permissions.sqlite3"),
            heal_database=str(self.root / "heal.sqlite3"),
            probe=self.probe,
        )

    def tearDown(self) -> None:
        try:
            self.supervisor.stop(self.spec)
        except Exception:  # noqa: BLE001 - teardown must not mask the test result
            pass

    def _wait(self, healthy: bool, timeout: float = 15.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.probe.check(self.spec).healthy is healthy:
                return True
            time.sleep(0.05)
        return self.probe.check(self.spec).healthy is healthy

    def break_service(self) -> None:
        """Write a state file the service cannot parse, then let it crash on read."""
        self.config.write_text('{"greeting": "hello",,,}', encoding="utf-8")
        self.probe.check(self.spec)
        self.assertTrue(self._wait(False), "the service did not crash on the broken state")


class SelfHealingLoopTests(HealingTestBase):
    def test_a_crashed_service_is_diagnosed_and_repaired(self) -> None:
        self.break_service()
        record = self.loop.heal(self.spec.service_id)

        self.assertEqual(record.outcome, Outcome.HEALED, record.refusal)
        self.assertFalse(record.before.healthy)
        self.assertTrue(record.after.healthy)
        self.assertIsNotNone(record.diagnosis)
        self.assertEqual(record.diagnosis.signature, "state.corrupt_config")
        self.assertIn("JSONDecodeError", " ".join(record.diagnosis.evidence))
        self.assertEqual([step.operation_id for step in record.steps], ["svc.state.restore", "svc.restart"])
        self.assertTrue(all(step.reversal.payload for step in record.steps))

    def test_the_journal_holds_before_diagnosis_operation_after_and_outcome(self) -> None:
        self.break_service()
        record = self.loop.heal(self.spec.service_id)
        attempt = self.loop.store.get(record.heal_id)
        self.assertTrue(attempt.task_id)
        self.assertTrue(self.loop.journal.verify_event_chain(attempt.task_id, "repair-1"))

        notes = [
            event.reason
            for event in self.loop.journal.list_events(attempt.task_id, "repair-1")
        ]
        joined = "\n".join(notes)
        self.assertIn("before: health=", joined)
        self.assertIn("diagnosis: state.corrupt_config", joined)
        self.assertIn("operation: svc.state.restore", joined)
        self.assertIn("inverse:", joined)
        self.assertIn("after: health=", joined)

        states = [
            event.current
            for event in self.loop.journal.list_events(attempt.task_id, "repair-1")
        ]
        self.assertEqual(states[-2], "succeeded")

    def test_undo_restores_the_exact_state_hash(self) -> None:
        self.break_service()
        broken_bytes = self.config.read_bytes()
        before_hash = self.loop.executor.state_hash(self.spec)

        record = self.loop.heal(self.spec.service_id)
        self.assertEqual(record.outcome, Outcome.HEALED)
        self.assertNotEqual(self.loop.executor.state_hash(self.spec), before_hash)

        result = self.loop.undo(record.heal_id)

        self.assertTrue(result.restored)
        self.assertEqual(result.actual_hash, before_hash)
        self.assertEqual(result.expected_hash, before_hash)
        self.assertEqual(self.config.read_bytes(), broken_bytes)
        self.assertFalse(self.supervisor.status(self.spec).running)
        self.assertEqual(self.loop.executor.state_hash(self.spec), before_hash)

    def test_undo_reverses_every_step_of_the_attempt(self) -> None:
        self.break_service()
        record = self.loop.heal(self.spec.service_id)
        result = self.loop.undo(record.heal_id)
        self.assertEqual(result.reverted_steps, len(record.steps))
        stored = self.loop.store.undos(record.heal_id)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["restored"], 1)

    def test_an_out_of_scope_repair_is_refused_and_not_recorded_as_a_fix(self) -> None:
        self.break_service()
        narrow = HealingPolicy(
            services={self.spec.service_id: self.spec},
            allowed_operations={self.spec.service_id: frozenset({"svc.status", "svc.restart"})},
            operator="test-operator",
        )
        strict = SelfHealingLoop(
            narrow,
            task_database=str(self.root / "tasks2.sqlite3"),
            permission_database=str(self.root / "permissions2.sqlite3"),
            heal_database=str(self.root / "heal2.sqlite3"),
            probe=self.probe,
        )
        before_hash = strict.executor.state_hash(self.spec)

        record = strict.heal(self.spec.service_id)

        self.assertEqual(record.outcome, Outcome.REFUSED)
        self.assertIn("not allowed", record.refusal)
        self.assertEqual(record.steps, ())
        self.assertIsNone(record.task_id)
        self.assertEqual(strict.executor.state_hash(self.spec), before_hash)
        self.assertFalse(self.probe.check(self.spec).healthy)
        self.assertEqual(strict.store.undos(record.heal_id), ())

    def test_an_unregistered_service_is_refused(self) -> None:
        record = self.loop.heal("no-such-service")
        self.assertEqual(record.outcome, Outcome.REFUSED)
        self.assertIn("not registered", record.refusal)
        self.assertEqual(record.steps, ())

    def test_a_healthy_service_needs_no_repair(self) -> None:
        record = self.loop.heal(self.spec.service_id)
        self.assertEqual(record.outcome, Outcome.HEALTHY)
        self.assertEqual(record.steps, ())
        self.assertEqual(record.before_state_hash, record.after_state_hash)

    def test_an_unknown_log_signature_escalates_instead_of_guessing(self) -> None:
        self.break_service()
        Path(self.spec.log_path).write_text("something nobody has a signature for\n", encoding="utf-8")
        record = self.loop.heal(self.spec.service_id)
        self.assertEqual(record.outcome, Outcome.ESCALATED)
        self.assertEqual(record.steps, ())
        self.assertIn("no allowlisted repair", record.refusal)

    def test_a_plan_bound_step_cannot_start_outside_the_gate(self) -> None:
        self.break_service()
        record = self.loop.heal(self.spec.service_id)
        attempt = self.loop.store.get(record.heal_id)
        with self.assertRaises(ValueError):
            self.loop.journal.start_step(attempt.task_id, "repair-1", retry=True)

    def test_a_journal_note_is_chained_and_does_not_change_state(self) -> None:
        self.break_service()
        record = self.loop.heal(self.spec.service_id)
        attempt = self.loop.store.get(record.heal_id)
        before = self.loop.journal.get_step(attempt.task_id, "repair-1")
        note = self.loop.journal.append_note(attempt.task_id, "repair-1", "extra evidence")
        after = self.loop.journal.get_step(attempt.task_id, "repair-1")
        self.assertEqual(note.previous, note.current)
        self.assertEqual(before.status, after.status)
        self.assertTrue(self.loop.journal.verify_event_chain(attempt.task_id, "repair-1"))

    def test_a_running_service_is_reported_as_running(self) -> None:
        status = self.supervisor.status(self.spec)
        self.assertTrue(status.running, status.detail)
        self.assertEqual(status.pid, int(Path(self.spec.pid_file).read_text().strip()))

    def test_a_pid_file_that_names_another_command_is_never_signalled(self) -> None:
        Path(self.spec.pid_file).write_text(str(os.getpid()), encoding="utf-8")
        status = self.supervisor.status(self.spec)
        self.assertFalse(status.running)
        self.assertIn("another command", status.detail)
        self.assertFalse(self.supervisor.stop(self.spec))
        self.assertFalse(Path(self.spec.pid_file).exists())

    def test_undo_stops_a_service_that_was_down_before_the_heal(self) -> None:
        self.break_service()
        record = self.loop.heal(self.spec.service_id)
        self.assertTrue(self.probe.check(self.spec).healthy)
        self.assertTrue(self.supervisor.status(self.spec).running)
        self.loop.undo(record.heal_id)
        self.assertFalse(self.supervisor.status(self.spec).running)

    def test_undo_of_an_attempt_that_executed_nothing_is_refused(self) -> None:
        record = self.loop.heal(self.spec.service_id)  # healthy: nothing executed
        with self.assertRaises(HealingError):
            self.loop.undo(record.heal_id)

    def test_undo_refuses_when_a_newer_attempt_ran_on_the_same_service(self) -> None:
        self.break_service()
        first = self.loop.heal(self.spec.service_id)
        self.break_service()
        second = self.loop.heal(self.spec.service_id)
        with self.assertRaises(HealingError):
            self.loop.undo(first.heal_id)
        self.assertTrue(self.loop.undo(second.heal_id).restored)

    def test_undo_cannot_be_applied_twice(self) -> None:
        self.break_service()
        record = self.loop.heal(self.spec.service_id)
        self.assertTrue(self.loop.undo(record.heal_id).restored)
        with self.assertRaises(HealingError):
            self.loop.undo(record.heal_id)


class ScopeGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="momo-heal-scope-"))
        state = root / "demo-web"
        state.mkdir(parents=True)
        self.spec = ServiceSpec(
            service_id="demo-web",
            state_dir=str(state),
            log_path=str(state / "service.log"),
            pid_file=str(state / "service.pid"),
            argv=(sys.executable, "-c", "pass"),
            config_path=str(state / "config.json"),
            backup_path=str(state / "config.backup.json"),
        )
        self.policy = HealingPolicy(
            services={"demo-web": self.spec},
            allowed_operations={"demo-web": ALLOWED},
            operator="test-operator",
        )
        self.guard = ScopeGuard(self.policy)

    def test_a_shell_metacharacter_in_a_typed_argument_is_refused(self) -> None:
        with self.assertRaises(ScopeRefusal):
            self.guard.check("svc.restart", {"service": "demo-web; rm -rf /"})

    def test_an_absolute_path_argument_is_refused(self) -> None:
        with self.assertRaises(ScopeRefusal):
            self.guard.check("svc.restart", {"service": "/etc/passwd"})

    def test_an_unknown_operation_is_refused(self) -> None:
        with self.assertRaises(ScopeRefusal):
            self.guard.check("fs.delete", {"service": "demo-web"})

    def test_an_operation_the_policy_does_not_allow_is_refused(self) -> None:
        narrow = HealingPolicy(
            services={"demo-web": self.spec},
            allowed_operations={"demo-web": frozenset({"svc.status"})},
            operator="test-operator",
        )
        with self.assertRaises(ScopeRefusal):
            ScopeGuard(narrow).check("svc.restart", {"service": "demo-web"})

    def test_a_free_text_reason_may_contain_punctuation(self) -> None:
        call = self.guard.check(
            "svc.restart",
            {"service": "demo-web", "reason": "the state file was corrupt; restart it"},
        )
        self.assertEqual(call.operation_id, "svc.restart")

    def test_a_control_character_in_the_reason_is_refused(self) -> None:
        with self.assertRaises(ScopeRefusal):
            self.guard.check("svc.restart", {"service": "demo-web", "reason": "bad\x00reason"})

    def test_a_plan_over_the_step_budget_is_refused(self) -> None:
        calls = tuple(
            self.guard.check("svc.restart", {"service": "demo-web"}) for _ in range(4)
        )
        with self.assertRaises(ScopeRefusal):
            self.guard.check_plan(calls)


if __name__ == "__main__":
    unittest.main()
