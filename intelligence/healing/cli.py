# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Command line for the healing loop: observe, heal, inspect the journal, undo.

    momo-heal --policy policy.json status demo-web
    momo-heal --policy policy.json heal demo-web
    momo-heal --policy policy.json journal heal-1a2b3c4d5e6f7788
    momo-heal --policy policy.json undo heal-1a2b3c4d5e6f7788

The policy file is the operator's written pre-authorization: which services
exist, which operations are allowed on each of them, and who granted it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .loop import SelfHealingLoop
from .models import HealingError, ServiceSpec
from .scope import HealingPolicy


def load_policy(path: str) -> HealingPolicy:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    services = {
        item["service_id"]: ServiceSpec(
            service_id=item["service_id"],
            state_dir=item["state_dir"],
            log_path=item["log_path"],
            pid_file=item["pid_file"],
            argv=tuple(item["argv"]),
            config_path=item.get("config_path"),
            backup_path=item.get("backup_path"),
            health_url=item.get("health_url"),
        )
        for item in document["services"]
    }
    return HealingPolicy(
        services=services,
        allowed_operations={
            service_id: frozenset(operations)
            for service_id, operations in document.get("allowed_operations", {}).items()
        },
        operator=document.get("operator", ""),
        max_steps=int(document.get("max_steps", 3)),
    )


def build_loop(args) -> SelfHealingLoop:
    policy = load_policy(args.policy)
    root = Path(args.state or policy.services[next(iter(policy.services))].state_dir).parent
    return SelfHealingLoop(
        policy,
        task_database=str(root / "momo-tasks.sqlite3"),
        permission_database=str(root / "momo-permissions.sqlite3"),
        heal_database=str(root / "momo-heal.sqlite3"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="momo-heal", description="Self-healing loop with undo")
    parser.add_argument("--policy", required=True, help="healing policy JSON")
    parser.add_argument("--state", help="directory for the loop's sqlite databases")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "heal"):
        command = sub.add_parser(name)
        command.add_argument("service")
    for name in ("undo", "journal"):
        command = sub.add_parser(name)
        command.add_argument("heal_id")
    sub.add_parser("attempts")

    args = parser.parse_args(argv)
    try:
        loop = build_loop(args)
        if args.command == "status":
            print(json.dumps(loop.observe(args.service).document(), indent=2))
        elif args.command == "heal":
            record = loop.heal(args.service)
            print(json.dumps(_record_document(record), indent=2))
        elif args.command == "undo":
            result = loop.undo(args.heal_id)
            print(json.dumps(
                {
                    "heal_id": result.heal_id,
                    "reverted_steps": result.reverted_steps,
                    "expected_hash": result.expected_hash,
                    "actual_hash": result.actual_hash,
                    "restored": result.restored,
                    "details": list(result.details),
                },
                indent=2,
            ))
        elif args.command == "journal":
            attempt = loop.store.get(args.heal_id)
            events = []
            if attempt.task_id:
                for step in attempt.steps:
                    for event in loop.journal.list_events(attempt.task_id, step.step_id):
                        events.append(
                            {
                                "step": event.step_id,
                                "at": event.at,
                                "from": event.previous,
                                "to": event.current,
                                "note": event.reason,
                            }
                        )
            print(json.dumps(events, indent=2))
        else:
            print(json.dumps(
                [
                    {
                        "heal_id": item.heal_id,
                        "service": item.service_id,
                        "outcome": item.outcome,
                        "created_at": item.created_at,
                        "steps": len(item.steps),
                    }
                    for item in loop.store.list_attempts()
                ],
                indent=2,
            ))
    except HealingError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    return 0


def _record_document(record) -> dict:
    return {
        "heal_id": record.heal_id,
        "service": record.service_id,
        "outcome": record.outcome.value,
        "before": record.before.document(),
        "diagnosis": record.diagnosis.document() if record.diagnosis else None,
        "steps": [
            {
                "step": step.step_id,
                "operation": step.operation_id,
                "detail": step.detail,
                "inverse": step.reversal.document(),
                "before_hash": step.before_hash,
                "after_hash": step.after_hash,
            }
            for step in record.steps
        ],
        "after": record.after.document() if record.after else None,
        "before_state_hash": record.before_state_hash,
        "after_state_hash": record.after_state_hash,
        "refusal": record.refusal,
    }


if __name__ == "__main__":
    raise SystemExit(main())
