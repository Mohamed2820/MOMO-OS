# MOMO OS — Self-Healing Loop with Recorded Inverses

**Status:** implemented on `feat/self-healing-undo`, Python only. It builds on the existing Execution Authorization Gate and the durable Step Execution Journal; it does not add a second authorization path, a second journal or a shell.

## 1. What it does

A registered service stops answering. The loop:

1. **Observes** the service with its own health check (`HTTP 200` on loopback), not with a process check alone.
2. **Diagnoses** by reading the tail of the service's real log and matching it against a small table of known failure signatures. Every diagnosis carries the log lines that prove it. An unmatched log is escalated, never guessed at.
3. **Proposes** a repair drawn only from a typed operation catalog (`svc.status`, `svc.start`, `svc.stop`, `svc.restart`, `svc.state.restore`). The scope guard checks the service is registered, the operation is allowed for it, and every argument stays inside that service's state directory.
4. **Executes behind the gate**: the repair becomes a plan-bound task whose steps start only through `ExecutionGate` with short-lived, single-use approval tokens bound to the step, its arguments digest and the plan digest.
5. **Captures the inverse before every step**: the exact prior bytes of a file it is about to replace, whether a process was running before it is restarted.
6. **Verifies**: the service must answer again before the attempt is called healed.
7. **Journals**: state before, diagnosis with evidence, the operation and its inverse, state after and the outcome — appended to the step journal's hash-chained event stream.
8. **Undoes**: `undo <heal-id>` applies the recorded inverses in reverse order and then proves the rollback by comparing a hash of the service state with the hash recorded before the attempt.

## 2. Components

| Component | Responsibility |
|---|---|
| `intelligence/healing/models.py` | Service definition, diagnosis, reversal and record types; the canonical state hash |
| `intelligence/healing/operations.py` | The complete typed operation catalog for repairs (strict schemas, risk classes) |
| `intelligence/healing/scope.py` | The scope boundary and the shape of a refusal |
| `intelligence/healing/probes.py` | HTTP health probe plus process evidence |
| `intelligence/healing/logscan.py` | Log tail reading, secret masking, signature table |
| `intelligence/healing/supervisor.py` | Process control for one registered service; refuses foreign pids |
| `intelligence/healing/executor.py` | Narrow dispatcher; captures and applies inverses |
| `intelligence/healing/records.py` | Durable attempts, executed steps, inverses and undo history |
| `intelligence/healing/loop.py` | The loop itself and `undo` |
| `intelligence/healing/cli.py` | `momo-heal status / heal / journal / undo / attempts` |
| `intelligence/execution/step_journal.py` | `append_note()`: evidence notes in the same hash chain as transitions |

## 3. The boundary

- Only services listed in the operator's healing policy exist for the loop. An unknown service is a refusal.
- Only operations allowed for that service can be proposed. An unknown or disallowed operation is a refusal.
- A repair may hold at most three steps.
- No shell: the service's `argv` is fixed in its definition, and a caller can never supply a command.
- Every argument that is a path must sit inside that service's state directory; absolute paths, `..`, control characters and shell metacharacters are refused. The free-text `reason` field is journal metadata, not dispatched, so it may carry punctuation but not control characters.
- The supervisor signals a pid only when `/proc/<pid>/cmdline` proves the process is the service it claims to manage. A recycled pid is forgotten, never signalled.
- A refusal executes nothing, starts no task, writes no step record, and is stored with outcome `refused` — never as a repair.

## 4. The reversal contract

Each executed step carries one of these inverses, captured before the step ran:

| Reversal kind | Captured | Applied by `undo` |
|---|---|---|
| `file_restore` | the file's exact prior bytes (base64 + SHA-256), or that it did not exist | writes those bytes back, or deletes the file; re-checks the digest |
| `process_state` | whether the process was running | starts it again, or stops it again |
| `package_remove` | the package and version a step installed | reserved for a package manager this build does not have; refuses rather than pretends |

`undo <heal-id>` reverts every step of that attempt in reverse order, then recomputes the service state hash — running state plus the digests of the service's own state files — and reports `restored: true` only when it equals the hash recorded before the attempt. The undo itself is journalled and stored.

Undo is deliberately LIFO per service: an attempt cannot be rolled back while a newer attempt that executed steps exists on the same service (roll back the newer one first), and an attempt cannot be undone twice.

## 5. Journal evidence

For every step, the journal holds, in one hash-chained stream:

```
[running->running] before: health=<probe result> state=<hash prefix>
[running->running] diagnosis: <signature> - <cause> | evidence: <log lines>
[running->running] operation: <operation id> | <what happened> | inverse: <how to undo>
[running->succeeded] Step completed and result recorded
[succeeded->succeeded] after: health=<probe result> state=<hash prefix>
```

Notes never change step state (`previous` equals `current`), and `verify_event_chain` covers them like any transition. Log lines are masked for passwords, tokens and API keys before they reach the journal.

## 6. Demo

```
python3 tools/heal-demo.py
```

The demo starts a real HTTP service (`tools/heal-demo-service.py`), breaks its state file so it crashes with a real `JSONDecodeError` in its own log, runs the loop, prints the journal, undoes the repair (hash before == hash after), shows an out-of-scope policy being refused with zero executed steps, and finally heals again so the service ends healthy.

## 7. Tests

`tests/test_self_healing_loop.py` covers, against a real process:

- a crashed service is diagnosed from its log and repaired;
- the journal holds before, diagnosis, operation, inverse, after and outcome, and the chain verifies;
- `undo` restores the exact pre-heal state hash and the exact prior file bytes;
- every step of an attempt is reverted and the undo is recorded;
- an out-of-scope repair is refused, executes nothing, starts no task and is not recorded as a fix;
- an unregistered service is refused;
- a healthy service needs no repair;
- an unknown log signature escalates instead of guessing;
- a plan-bound step cannot start outside the gate;
- a journal note is chained and does not change state;
- undo of an attempt that executed nothing is refused;
- the scope guard refuses metacharacters, absolute paths, unknown operations, disallowed operations, control characters and oversized plans, while allowing a punctuated free-text reason.

## 8. Limits

- **Approver identity is not authenticated.** The policy's `operator` string is audit metadata, exactly as the execution gate documents. A real human identity/session binding is still Gate B work.
- **The inverse is captured, not transactional.** A crash between the snapshot and the write can leave a step recorded as `needs_review` with no inverse; the journal already quarantines such steps and the undo path refuses them rather than guessing.
- **No systemd backend yet.** Process control is a supervised pid with a pid file; unit-file services need a backend that records the unit's prior enable/active state.
- **No package manager.** The `package_remove` inverse exists in the model but this build has no manager to drive it.
- **In-process, not an OS boundary.** A process with write access to the databases can still bypass the gate, as the gate documentation already states.
