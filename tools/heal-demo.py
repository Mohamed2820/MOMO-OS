#!/usr/bin/env python3
# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""End-to-end demo: break a real service, heal it through the gate, undo it.

Run it from the repository root:

    python3 tools/heal-demo.py

It prints the state before, the diagnosis read from the service's own log, the
operation the gate approved, the state after, the journal entries, a refused
out-of-scope attempt, and finally an undo that must reproduce the pre-heal state
hash exactly.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from intelligence.healing import (  # noqa: E402
    HealingPolicy,
    ProcessSupervisor,
    SelfHealingLoop,
    ServiceProbe,
    ServiceSpec,
)

SERVICE_SCRIPT = ROOT / "tools" / "heal-demo-service.py"
GOOD_CONFIG = {"greeting": "hello from demo-web", "revision": 3}
ALLOWED = frozenset({"svc.status", "svc.restart", "svc.state.restore"})


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for(spec: ServiceSpec, probe: ServiceProbe, healthy: bool, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if probe.check(spec).healthy is healthy:
            return True
        time.sleep(0.1)
    return probe.check(spec).healthy is healthy


def build(root: Path, port: int) -> ServiceSpec:
    state = root / "demo-web"
    state.mkdir(parents=True, exist_ok=True)
    config = state / "config.json"
    backup = state / "config.backup.json"
    config.write_text(json.dumps(GOOD_CONFIG, indent=2), encoding="utf-8")
    backup.write_text(json.dumps(GOOD_CONFIG, indent=2), encoding="utf-8")
    return ServiceSpec(
        service_id="demo-web",
        state_dir=str(state),
        log_path=str(state / "service.log"),
        pid_file=str(state / "service.pid"),
        argv=(sys.executable, str(SERVICE_SCRIPT), "--state", str(state), "--port", str(port)),
        config_path=str(config),
        backup_path=str(backup),
        health_url=f"http://127.0.0.1:{port}/healthz",
    )


def rule(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 66 - len(title)))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="/tmp/momo-heal-demo")
    args = parser.parse_args()
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    port = free_port()
    spec = build(root, port)
    supervisor = ProcessSupervisor()
    probe = ServiceProbe(supervisor)

    rule("1. a real service comes up")
    supervisor.start(spec)
    print(f"service {spec.service_id} pid={supervisor.status(spec).pid} port={port}")
    if not wait_for(spec, probe, True):
        print("the demo service did not come up; aborting")
        return 1
    print(f"health: {probe.check(spec).detail}")

    rule("2. the service is broken")
    Path(spec.config_path).write_text('{"greeting": "hello",,,}', encoding="utf-8")
    print(f"wrote an unparsable state file: {Path(spec.config_path).read_text()!r}")
    probe.check(spec)
    time.sleep(0.3)
    before = probe.check(spec)
    print(f"health now: {before.detail}")
    print("log tail:")
    for line in Path(spec.log_path).read_text(encoding="utf-8", errors="replace").splitlines()[-6:]:
        print("   | " + line)

    rule("3. the loop diagnoses and repairs behind the gate")
    policy = HealingPolicy(
        services={spec.service_id: spec},
        allowed_operations={spec.service_id: ALLOWED},
        operator="demo-operator",
    )
    loop = SelfHealingLoop(
        policy,
        task_database=str(root / "momo-tasks.sqlite3"),
        permission_database=str(root / "momo-permissions.sqlite3"),
        heal_database=str(root / "momo-heal.sqlite3"),
    )
    record = loop.heal(spec.service_id)
    print(f"outcome: {record.outcome.value}")
    if record.refusal:
        print(f"reason:  {record.refusal}")
    print(f"before:  {record.before.detail}")
    if record.diagnosis:
        print(f"cause:   {record.diagnosis.signature} - {record.diagnosis.cause}")
        for line in record.diagnosis.evidence:
            print("   evidence | " + line)
    for step in record.steps:
        print(f"step {step.step_id}: {step.operation_id} -> {step.detail}")
        print(f"   inverse: {step.reversal.description}")
    print(f"after:   {record.after.detail if record.after else 'n/a'}")

    rule("4. the journal")
    attempt = loop.store.get(record.heal_id)
    if attempt.task_id and attempt.steps:
        for step in attempt.steps:
            for event in loop.journal.list_events(attempt.task_id, step.step_id):
                print(f"[{event.step_id}] {event.previous}->{event.current}: {event.reason}")
        print(f"event chain verified: {loop.journal.verify_event_chain(attempt.task_id, attempt.steps[0].step_id)}")
    else:
        print("nothing was executed, so the journal holds no step events")

    rule("5. undo returns the system to the exact pre-heal state")
    print(f"hash before heal: {record.before_state_hash}")
    undo = loop.undo(record.heal_id)
    for detail in undo.details:
        print("   reverted | " + detail)
    print(f"hash after undo:  {undo.actual_hash}")
    print(f"restored exactly: {undo.restored}")
    after_undo = probe.check(spec)
    print(f"service state now: {after_undo.detail} (it was down before the heal)")

    rule("6. an out-of-scope repair is refused and executed nothing")
    narrow = HealingPolicy(
        services={spec.service_id: spec},
        allowed_operations={spec.service_id: frozenset({"svc.status", "svc.restart"})},
        operator="demo-operator",
    )
    strict = SelfHealingLoop(
        narrow,
        task_database=str(root / "momo-tasks.sqlite3"),
        permission_database=str(root / "momo-permissions.sqlite3"),
        heal_database=str(root / "momo-heal.sqlite3"),
    )
    refused = strict.heal(spec.service_id)
    print(f"outcome: {refused.outcome.value} - {refused.refusal}")
    print(f"steps executed: {len(refused.steps)} (must be 0)")
    print(f"diagnosis still recorded: {refused.diagnosis.signature if refused.diagnosis else 'none'}")

    rule("7. healing again leaves the service healthy")
    second = loop.heal(spec.service_id)
    print(f"outcome: {second.outcome.value} after: {second.after.detail if second.after else 'n/a'}")
    supervisor.stop(spec)
    print("\ndemo complete: root = " + str(root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
