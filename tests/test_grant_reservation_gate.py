"""A step that never starts must not cost the grant that was reserved for it."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from intelligence.runtime.execution_gate import AuthorizationDenied, ExecutionGate
from intelligence.runtime.momo_runtime import CapabilityGrant, Risk, TaskStatus
from intelligence.runtime.orchestrator import AgentRegistry, AgentSpec, Plan, PlanStep
from intelligence.runtime.task_coordinator import TaskCoordinator

ARGS_1 = "1" * 64


class ReservationGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        registry = AgentRegistry()
        registry.register(AgentSpec(
            role="researcher", domains=frozenset({"research"}),
            capabilities=frozenset({"web.read"}), max_risk=Risk.R1,
        ))
        self.task_db = root / "tasks.sqlite3"
        self.permissions_db = root / "permissions.sqlite3"
        self.coordinator = TaskCoordinator(registry, self.task_db, self.permissions_db)
        self.gate = ExecutionGate(self.coordinator)
        self.plan = Plan("Inspect public status", (
            PlanStep("inspect", "Inspect status", "researcher", "research",
                     frozenset({"web.read"}), Risk.R1),
        ))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def task(self):
        task = self.coordinator.create_task(self.plan.goal, Risk.R1, self.plan)
        self.coordinator.permissions.add_grant(CapabilityGrant(
            subject="researcher", action="research", resource=task.task_id,
            risk=Risk.R1, expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            max_uses=1,
        ))
        return task

    def uses(self) -> int:
        with sqlite3.connect(str(self.permissions_db)) as connection:
            row = connection.execute("SELECT uses FROM capability_grants").fetchone()
        return row[0] if row else 0

    def reservations(self) -> list[tuple]:
        with sqlite3.connect(str(self.permissions_db)) as connection:
            return connection.execute(
                "SELECT reservation_id, state FROM grant_reservations"
            ).fetchall()

    def test_a_refused_start_hands_the_grant_back(self) -> None:
        task = self.task()
        with self.assertRaises(AuthorizationDenied):
            self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        self.assertEqual(self.uses(), 0)
        self.assertEqual([state for _, state in self.reservations()], ["released"])

    def test_a_retry_after_a_refusal_costs_one_use_in_total(self) -> None:
        task = self.task()
        with self.assertRaises(AuthorizationDenied):
            self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        self.gate.start_task_execution(task.task_id, self.plan)
        started = self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        self.assertEqual(started.status.value, "running")
        self.assertEqual(self.uses(), 1)
        self.assertEqual([state for _, state in self.reservations()], ["committed"])

    def test_a_successful_start_commits_one_reservation(self) -> None:
        task = self.task()
        self.gate.start_task_execution(task.task_id, self.plan)
        self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        self.assertEqual(self.uses(), 1)
        self.assertEqual(len(self.reservations()), 1)
        self.assertEqual(self.reservations()[0][1], "committed")

    def test_without_a_grant_nothing_is_reserved(self) -> None:
        task = self.coordinator.create_task(self.plan.goal, Risk.R1, self.plan)
        self.gate.start_task_execution(task.task_id, self.plan)
        with self.assertRaises(AuthorizationDenied):
            self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        self.assertEqual(self.reservations(), [])

    def test_the_same_step_start_always_uses_the_same_reservation(self) -> None:
        task = self.task()
        with self.assertRaises(AuthorizationDenied):
            self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        first = self.reservations()[0][0]
        with self.assertRaises(AuthorizationDenied):
            self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        self.assertEqual([identifier for identifier, _ in self.reservations()], [first])

    def test_the_task_stays_executing_after_a_refused_step(self) -> None:
        task = self.task()
        self.gate.start_task_execution(task.task_id, self.plan)
        self.gate.start_step(task.task_id, self.plan, "inspect", ARGS_1)
        self.assertEqual(
            self.coordinator.tasks.get_task(task.task_id).status, TaskStatus.EXECUTING
        )


if __name__ == "__main__":
    unittest.main()
