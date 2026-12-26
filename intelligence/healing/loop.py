# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""The self-healing loop: observe, diagnose, repair behind the gate, journal, undo.

The loop owns no authority of its own. Every repair it wants to perform is a
typed operation that the scope guard must admit, that becomes a plan-bound step,
and that starts only through ``ExecutionGate`` with a short-lived approval token.
What the loop adds is the part the gate cannot: reading the service's real log,
choosing a repair that is actually allowlisted, capturing the inverse of each
step before it runs, and writing the whole story — state before, diagnosis,
operation, state after, outcome — into the hash-chained step journal.

``undo`` walks those captured inverses backwards and then proves the result by
comparing a hash of the service state with the hash recorded before the attempt.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone

from intelligence.execution.operations import OperationCall
from intelligence.runtime.approval_store import ApprovalStore
from intelligence.runtime.execution_gate import ExecutionGate
from intelligence.runtime.momo_runtime import Risk
from intelligence.runtime.orchestrator import AgentRegistry, AgentSpec, Plan, PlanStep
from intelligence.runtime.task_coordinator import TaskCoordinator

from . import logscan
from .executor import HealingExecutor
from .models import (
    Diagnosis,
    ExecutedStep,
    HealingError,
    HealRecord,
    HealthStatus,
    Outcome,
    ServiceSpec,
)
from .probes import ServiceProbe
from .records import HealStore
from .scope import HealingPolicy, ScopeGuard, ScopeRefusal

AGENT_ROLE = "healing-agent"
AGENT_DOMAINS = frozenset({"svc.observe", "svc.control", "svc.state"})
AGENT_CAPABILITIES = frozenset({"svc.control", "svc.state"})
APPROVAL_TTL_SECONDS = 120
_DOMAIN_FOR_OPERATION = {
    "svc.status": "svc.observe",
    "svc.restart": "svc.control",
    "svc.start": "svc.control",
    "svc.stop": "svc.control",
    "svc.state.restore": "svc.state",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(document: object) -> str:
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class UndoResult:
    undo_id: str
    heal_id: str
    applied_at: str
    reverted_steps: int
    expected_hash: str
    actual_hash: str
    restored: bool
    details: tuple[str, ...]


class SelfHealingLoop:
    def __init__(
        self,
        policy: HealingPolicy,
        *,
        task_database: str,
        permission_database: str,
        heal_database: str | None = None,
        coordinator: TaskCoordinator | None = None,
        store: HealStore | None = None,
        executor: HealingExecutor | None = None,
        probe: ServiceProbe | None = None,
        approvals: ApprovalStore | None = None,
        gate: ExecutionGate | None = None,
    ) -> None:
        self.policy = policy
        self.guard = ScopeGuard(policy)
        self.coordinator = coordinator or TaskCoordinator(
            self._registry(), task_database, permission_database,
        )
        self.approvals = approvals or ApprovalStore(self.coordinator)
        self.gate = gate or ExecutionGate(self.coordinator)
        self.store = store or HealStore(heal_database or task_database)
        self.executor = executor or HealingExecutor()
        self.probe = probe or self.executor.probe
        self.journal = self.coordinator.execution

    @staticmethod
    def _registry() -> AgentRegistry:
        registry = AgentRegistry()
        registry.register(
            AgentSpec(
                role=AGENT_ROLE,
                domains=AGENT_DOMAINS,
                capabilities=AGENT_CAPABILITIES,
                max_risk=Risk.R3,
            )
        )
        return registry

    # ---- observation -------------------------------------------------
    def observe(self, service_id: str) -> HealthStatus:
        return self.probe.check(self.policy.service(service_id))

    # ---- the loop ----------------------------------------------------
    def heal(self, service_id: str) -> HealRecord:
        heal_id = "heal-" + secrets.token_hex(8)
        created = _now()
        try:
            spec = self.policy.service(service_id)
        except ScopeRefusal as refusal:
            return self._record_refusal(heal_id, service_id, created, str(refusal), None)

        before_state = self.executor.snapshot(spec)
        before_hash = self.executor.state_hash(spec)
        self.store.open_attempt(heal_id, service_id, created, before_state, before_hash)
        before = self.probe.check(spec)
        if before.healthy:
            return self._save(
                HealRecord(
                    heal_id=heal_id,
                    service_id=service_id,
                    task_id=None,
                    outcome=Outcome.HEALTHY,
                    before=before,
                    diagnosis=None,
                    steps=(),
                    after=before,
                    before_state_hash=before_hash,
                    after_state_hash=before_hash,
                    created_at=created,
                ),
                before_state,
                before_state,
            )

        diagnosis = logscan.diagnose(spec)
        if not diagnosis.repairable:
            record = HealRecord(
                heal_id=heal_id,
                service_id=service_id,
                task_id=None,
                outcome=Outcome.ESCALATED,
                before=before,
                diagnosis=diagnosis,
                steps=(),
                after=before,
                before_state_hash=before_hash,
                after_state_hash=before_hash,
                created_at=created,
                refusal=f"no allowlisted repair for signature {diagnosis.signature}",
            )
            return self._save(record, before_state, before_state)

        try:
            calls = self._plan_calls(spec, diagnosis)
        except ScopeRefusal as refusal:
            return self._record_refusal(heal_id, service_id, created, str(refusal), before, diagnosis, before_state, before_hash)

        executed: list[ExecutedStep] = []
        task = None
        failure = ""
        try:
            task, plan, steps = self._open_task(spec, diagnosis, calls)
            for call, step in zip(calls, steps, strict=True):
                executed.append(
                    self._run_step(spec, plan, task.task_id, step, call, heal_id, before, diagnosis)
                )
        except ScopeRefusal as refusal:
            return self._record_refusal(heal_id, service_id, created, str(refusal), before, diagnosis, before_state, before_hash, tuple(executed), task)
        except Exception as error:  # noqa: BLE001 - every failure must reach the journal
            failure = f"{type(error).__name__}: {error}"

        after = self.probe.check(spec)
        healthy = after.healthy and not failure
        record = HealRecord(
            heal_id=heal_id,
            service_id=service_id,
            task_id=task.task_id if task is not None else None,
            outcome=Outcome.HEALED if healthy else Outcome.FAILED,
            before=before,
            diagnosis=diagnosis,
            steps=tuple(executed),
            after=after,
            before_state_hash=before_hash,
            after_state_hash=self.executor.state_hash(spec),
            created_at=created,
            refusal=failure,
        )
        return self._save(record, before_state, self.executor.snapshot(spec))

    # ---- undo --------------------------------------------------------
    def undo(self, heal_id: str) -> UndoResult:
        attempt = self.store.get(heal_id)
        if not attempt.steps:
            raise HealingError(f"{heal_id} executed nothing, so there is nothing to undo")
        if self.store.undos(heal_id):
            raise HealingError(f"{heal_id} was already undone")
        newer = [
            item for item in self.store.list_attempts()
            if item.service_id == attempt.service_id and item.steps
            and item.sequence > attempt.sequence
        ]
        if newer:
            raise HealingError(
                f"a newer attempt on {attempt.service_id} ({newer[-1].heal_id}) ran after "
                f"{heal_id}; undo that one first"
            )
        spec = self.policy.service(attempt.service_id)
        details: list[str] = []
        if attempt.task_id:
            for step in attempt.steps:
                self.journal.verify_event_chain(attempt.task_id, step.step_id)
        for step in reversed(attempt.steps):
            detail = self.executor.apply_reversal(spec, step.reversal)
            details.append(f"{step.operation_id}: {detail}")
            if attempt.task_id:
                self.journal.append_note(
                    attempt.task_id, step.step_id, f"undo: {step.operation_id} reverted - {detail}",
                )
        actual = self.executor.state_hash(spec)
        restored = actual == attempt.before_hash
        result = UndoResult(
            undo_id="undo-" + secrets.token_hex(8),
            heal_id=heal_id,
            applied_at=_now(),
            reverted_steps=len(attempt.steps),
            expected_hash=attempt.before_hash,
            actual_hash=actual,
            restored=restored,
            details=tuple(details),
        )
        self.store.record_undo(result)
        if attempt.task_id:
            self.journal.append_note(
                attempt.task_id,
                attempt.steps[0].step_id,
                f"undo: state hash {'matches' if restored else 'does NOT match'} the pre-heal hash "
                f"({attempt.before_hash[:16]}...)",
            )
        return result

    # ---- internals ---------------------------------------------------
    def _plan_calls(self, spec: ServiceSpec, diagnosis: Diagnosis) -> tuple[OperationCall, ...]:
        calls = []
        for operation_id in diagnosis.repair:
            arguments: dict[str, object] = {"service": spec.service_id}
            if diagnosis.cause:
                arguments["reason"] = diagnosis.cause[:200]
            calls.append(self.guard.check(operation_id, arguments))
        self.guard.check_plan(tuple(calls))
        return tuple(calls)

    def _open_task(self, spec: ServiceSpec, diagnosis: Diagnosis, calls: tuple[OperationCall, ...]):
        steps = tuple(
            PlanStep(
                step_id=f"repair-{index + 1}",
                description=f"{call.operation_id} on {spec.service_id}",
                agent_role=AGENT_ROLE,
                domain=_DOMAIN_FOR_OPERATION[call.operation_id],
                required_capabilities=frozenset(self._capabilities(call)),
                risk=Risk.R3,
                depends_on=(() if index == 0 else (f"repair-{index}",)),
            )
            for index, call in enumerate(calls)
        )
        plan = Plan(goal=f"self-heal {spec.service_id}: {diagnosis.cause}"[:200], steps=steps)
        task = self.coordinator.create_task(goal=plan.goal, risk=Risk.R3, plan=plan)
        task_token = self.approvals.issue(
            task.task_id, plan, self.policy.operator, APPROVAL_TTL_SECONDS,
        )
        self.gate.start_task_execution(task.task_id, plan, task_token)
        return task, plan, steps

    @staticmethod
    def _capabilities(call: OperationCall) -> tuple[str, ...]:
        from .operations import operation as operation_spec

        return operation_spec(call.operation_id).capabilities

    def _run_step(
        self,
        spec: ServiceSpec,
        plan: Plan,
        task_id: str,
        step: PlanStep,
        call: OperationCall,
        heal_id: str,
        before: HealthStatus,
        diagnosis: Diagnosis,
    ) -> ExecutedStep:
        token = self.approvals.issue(
            task_id, plan, self.policy.operator, APPROVAL_TTL_SECONDS,
            step_id=step.step_id, args_sha256=call.digest,
        )
        self.gate.start_step(task_id, plan, step.step_id, call.digest, token)
        self.journal.append_note(
            task_id, step.step_id,
            f"before: health={before.detail} state={self.executor.state_hash(spec)[:16]}",
        )
        self.journal.append_note(
            task_id, step.step_id,
            f"diagnosis: {diagnosis.signature} - {diagnosis.cause} | evidence: "
            + " / ".join(diagnosis.evidence),
        )
        try:
            result = self.executor.execute(call, spec)
        except Exception as error:  # noqa: BLE001 - a failed side effect must be reconciled
            self.coordinator.execution.finish_step(
                task_id, step.step_id, success=False,
                error=f"{type(error).__name__}: {error}",
            )
            raise
        self.journal.append_note(
            task_id, step.step_id,
            f"operation: {call.operation_id} | {result.detail} | inverse: {result.reversal.description}",
        )
        self.coordinator.execution.finish_step(
            task_id, step.step_id, success=True,
            result_sha256=_digest({"detail": result.detail, "after": result.after_hash}),
        )
        self.journal.append_note(
            task_id, step.step_id,
            f"after: health={self.probe.check(spec).detail} state={result.after_hash[:16]}",
        )
        record = ExecutedStep(
            heal_id=heal_id,
            step_id=step.step_id,
            operation_id=call.operation_id,
            arguments_digest=call.digest,
            reversal=result.reversal,
            before_hash=result.before_hash,
            after_hash=result.after_hash,
            executed_at=_now(),
            detail=result.detail,
        )
        self.store.save_step(record)
        return record

    def _save(self, record: HealRecord, before_state: dict, after_state: dict) -> HealRecord:
        self.store.save_attempt(record, before_state, after_state)
        return record

    def _record_refusal(
        self,
        heal_id: str,
        service_id: str,
        created: str,
        reason: str,
        before: HealthStatus | None,
        diagnosis: Diagnosis | None = None,
        before_state: dict | None = None,
        before_hash: str = "",
        steps: tuple[ExecutedStep, ...] = (),
        task=None,
    ) -> HealRecord:
        record = HealRecord(
            heal_id=heal_id,
            service_id=service_id,
            task_id=task.task_id if task is not None else None,
            outcome=Outcome.REFUSED,
            before=before or HealthStatus(False, "not observed", created),
            diagnosis=diagnosis,
            steps=steps,
            after=None,
            before_state_hash=before_hash,
            after_state_hash=before_hash,
            created_at=created,
            refusal=reason,
        )
        return self._save(record, before_state or {}, before_state or {})
