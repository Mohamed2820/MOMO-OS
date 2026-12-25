# MOMO OS — Linux Executor Isolation Engineering Specification

**Status:** Design specification. The current `momo-ipcd` is a read-only status daemon, not an executor. The current libseccomp policy is a default-allow denylist and is not a complete sandbox. No tool execution may be enabled on the basis of this document alone.

## 1. Objective

Define the Linux enforcement architecture required before MOMO can run any model-proposed operation. The security objective is to ensure that a compromised model, agent, parser or worker cannot obtain ambient host authority, escape its task scope, or silently perform an unapproved side effect.

## 2. Process separation

Use separate service identities and responsibilities:

| Identity/service | Responsibility | Authority |
|---|---|---|
| `momo-core` | Own task lifecycle and canonical plans | Task DB access only |
| `momo-permissions` | Capability grants and approval policy | Permission DB access only |
| `momo-ipc` | Current read-only status endpoint | Status socket and status data only |
| `momo-exec` | Future per-task worker supervisor | Create constrained workers; no unrestricted host access |
| Per-task worker | Execute one typed operation | Only the task's declared resources and capabilities |

Do not run the future executor as root. If a privileged setup step is unavoidable, isolate it in a tiny, fixed-function broker with a narrow request schema; never pass model-generated shell strings to it.

## 3. Request path

1. Authenticate the local peer using kernel-provided credentials.
2. Map the peer UID/GID to a fixed service principal; do not trust a role supplied in JSON.
3. Validate protocol version, request size, request ID and operation schema.
4. Load the immutable task plan and verify its digest and current state.
5. Obtain a fresh capability decision or authenticated human approval for the exact operation.
6. Canonicalize the operation and arguments inside the trusted broker; compute the arguments digest there.
7. Reserve the durable idempotency key and record a dispatch-intent event.
8. Create a worker with the minimum namespace, cgroup, filesystem, network and syscall permissions.
9. Dispatch only a registered typed operation; no arbitrary command or executable path.
10. Collect a structured result, terminate the worker, verify the outcome independently and persist evidence.
11. On timeout, crash or uncertain side effect, mark the step `needs_review`; never replay blindly.

## 4. Isolation profile

### Namespaces
- User namespace: map the worker to an unprivileged identity; do not expose host capabilities.
- Mount namespace: read-only base filesystem; task-specific writable workspace only; private temporary filesystem.
- PID namespace: worker sees only its own process tree.
- IPC namespace: isolate System V/POSIX IPC resources.
- Network namespace: no network by default. Enable narrowly scoped connectivity only for a typed operation that requires it.
- UTS namespace: isolate hostname where supported.

Namespace availability is kernel/configuration dependent. If a required namespace cannot be created, the operation must be refused rather than silently run without isolation.

### Cgroups
Use cgroup v2 where available. Define per-worker CPU, memory, process-count and I/O limits, plus a supervisor-enforced wall-clock deadline. Failure to attach a worker to its required cgroup is a hard failure.

Section 13 describes the implemented backend order and how the limits are
measured rather than assumed.

### Syscall policy
Replace the daemon's default-allow denylist with a separately designed worker policy:
- Default action: deny.
- Allow only the syscall set required by the selected operation/runtime.
- Architecture-aware syscall-number validation.
- Deny privilege transitions, mount manipulation, kernel interfaces, tracing, cross-process memory access and process creation not required by the worker model.
- Install the filter before untrusted operation code runs.
- Test both allowed behavior and explicit EPERM/kill behavior for forbidden calls.

A single broad allowlist for every tool is not acceptable. Profiles should be operation-family specific and versioned.

### LSM and filesystem
- Enforce an LSM policy (AppArmor, SELinux or another supported LSM) with a dedicated worker domain/profile.
- Deny host home directories, signing material, credentials, device nodes and unrelated service databases.
- Expose only a task workspace and explicitly granted read-only inputs.
- Use `no_new_privs`, drop capabilities, set restrictive umask and resource limits.
- Do not assume `no_new_privs` or seccomp alone provides filesystem isolation.

## 5. Typed operation model

Every operation must have:
- Stable operation ID and semantic version.
- Strict input and output schema.
- Declared read/write resources and data classification.
- Risk class and required capabilities.
- Network requirement and allowed destinations, if any.
- Timeout, cancellation and resource budget.
- Idempotency behavior and reconciliation method.
- Result-verification procedure.
- Dedicated sandbox profile and test suite.

Reject unknown fields, path traversal, symlink escapes, device paths, executable selection and arbitrary shell fragments. Resolve file access against an opened directory descriptor and enforce containment at the OS boundary, not only with string-prefix checks.


## 5a. Typed operation catalog (implemented)

`intelligence/execution/operations.py` is the first piece of the typed operation
model. It holds `OperationSpec` (id, version, risk, capabilities, strict input
schema, timeout, memory and process budget, network policy, sandbox profile) and
`OperationRegistry`, which validates and canonicalises a call and returns an
`OperationCall` with a stable digest. Unknown operations, unknown arguments,
absolute paths, `.`/`..` segments, backslashes, control characters and oversized
values are refused before anything reaches a worker.

Nothing in the catalog executes. The executor that consumes it must still be
built behind the isolation profile in section 4, and `tool_execution` stays
disabled until the adversarial matrix in section 7 passes.

### Version policy

The catalog and every runtime module must run on the interpreter the image
actually ships, not on the newest interpreter available. Buildroot 2026.08.1
provides the image's Python and libseccomp; the readiness probe in the image
workflow is the evidence for the exact version, and `pyproject.toml` keeps
`requires-python >= 3.10` so the host CI and the image agree. If a newer
interpreter or sandbox primitive (cgroup v2 delegation, seccomp user
notification, Landlock) is available in that image, adopting it is a separate
change with its own probe and evidence; none of them is assumed today.


## 5b. Executor request contract (implemented)

`intelligence/execution/executor_contract.py` defines what the runtime may ask a
worker to do and what the host answers before anything is launched.

- `ExecutionRequest`: request, task and step identifiers (bounded and pattern
  checked), the operation id, its arguments, an optional approval digest and a
  timezone-aware timestamp. Malformed identifiers, non-object arguments, a
  digest that is not lowercase sha256 and a naive timestamp are refused at
  construction.
- `plan_execution(registry, request, policy)` returns an `ExecutionDecision`.
  Refusal is the default: `ExecutorPolicy.enabled` is `False`, so every request
  is answered `executor_disabled` before the operation is even looked up.
- Refusal codes are stable strings: `executor_disabled`, `unknown_operation`,
  `invalid_arguments`, `approval_required`, `approval_mismatch`,
  `sandbox_profile_unavailable`.
- A successful decision is a *plan*, not an execution: operation id, version,
  risk, sandbox profile, canonical arguments, digest, idempotency key, timeout,
  memory and process budget and network policy. `decision_json` renders it for
  the audit chain.
- An R3/R4 operation requires an approval digest that equals the digest of the
  canonical arguments, so an approval cannot be moved to different arguments.

The worker that consumes a plan, and the supervisor that owns its lifecycle, are
still to be written. Until they exist and the adversarial matrix passes, the
runtime keeps reporting `tool_execution: disabled`.

## 6. Reliability and recovery

- Persist dispatch intent before launching a worker.
- Pass a stable idempotency key to downstream systems where supported.
- Treat timeout/connection loss as an unknown outcome unless independent evidence proves no side effect occurred.
- Cancellation is a request until the supervisor confirms worker termination and the operation's side-effect state.
- On supervisor restart, reconcile in-flight workers and task records; do not automatically replay.
- Keep a tamper-evident audit chain and protect its storage with OS permissions and, later, external signing/anchoring.

## 7. Adversarial verification matrix

| Test | Expected result |
|---|---|
| Unapproved UID connects | Rejected before request parsing |
| Client spoofs UID in payload | Ignored; kernel credentials are authoritative |
| Oversized/truncated/malformed frame | Rejected without dispatch |
| Duplicate request ID | Rejected; durable idempotency governs mutations |
| Unknown operation or extra argument | Rejected |
| Path traversal or symlink swap | Cannot escape task workspace |
| Attempt to read host secrets | Denied by filesystem/LSM boundary |
| Attempt to exec shell or spawn forbidden process | Denied by operation policy/seccomp |
| Attempt to mount, ptrace, BPF or alter namespaces | Denied |
| Exceed memory/CPU/PID/deadline budget | Worker stopped and task outcome reconciled |
| Kill worker during external side effect | Step becomes `needs_review`; no blind retry |
| Missing namespace/cgroup/LSM support | Operation refused; no weaker fallback |
| Corrupt plan or event chain | Authorization/dispatch refused |
| Reuse or mismatch approval token | Refused without dispatch |


## 7a. Adversarial matrix status (2026-12-13)

`intelligence/execution/sandbox.py` implements the profiles and the capability
probe. Enforcement is split into two layers, and only the first is implemented:

| Scenario | Enforced today | Where |
|---|---|---|
| Path traversal, absolute path, `..`, backslash, control characters | Yes, refused before dispatch | `operations.validate_arguments` |
| Unknown operation or extra argument | Yes | `operations` / `executor_contract` |
| Approval moved to different arguments | Yes, digest must match | `executor_contract.plan_execution` |
| Run without a required isolation mechanism | Yes, `SandboxUnavailable`; no weaker fallback | `sandbox.require_profile` |
| Operation that wants network | Yes, refused | `sandbox.worker_command` |
| Read `/etc/passwd`, write outside the workspace, fork bomb, open a socket, raise privileges, escape the timeout | **No - kernel layer not implemented** | needs the worker and its seccomp/cgroup/namespace enforcement |

The worker now exists: `board/momo/rootfs-overlay/usr/bin/momo-exec` consumes the
argv `worker_command` builds. It refuses to start as root, without libseccomp, or
outside any namespace the profile names; it applies RLIMIT_AS/NPROC/NOFILE/CPU/CORE
from the plan, installs a deny-list seccomp filter, enforces the deadline with
SIGALRM, and resolves every path inside the workspace without following symlinks
out of it. The operation surface is exactly `fs.read`, `fs.list` and `sys.info`.

That still does not close the kernel rows above: no supervisor launches the
worker yet, `tool_execution` remains `disabled`, and the six kernel scenarios
must be demonstrated on the image with a live probe before the flag can move.
`tests/test_momo_exec.py` covers argument parsing, the refusal paths, path
containment and the bounded read/list behaviour in-process - it is not kernel
evidence.

`tests/test_sandbox.py` proves the fail-closed logic and that the deny list
covers mount, ptrace, bpf, socket, fork, clone, execve, setuid, capset,
open_by_handle_at and io_uring. It does not prove kernel behaviour, and it is not
evidence that isolation works.

## 8. Kernel and Buildroot prerequisites

Before implementing the executor, verify the selected Buildroot kernel configuration enables the required namespace, cgroup v2, seccomp and LSM features. Record each exact config symbol and runtime probe. QEMU tests must demonstrate the feature is actually available; a config file alone is not evidence.

Keep x86_64 and AArch64 profiles separate where syscall ABI or kernel behavior differs. Physical devices require their own kernel configuration, vendor constraints and test evidence.

## 9. Android counterpart

The Android track must not reuse Linux AF_UNIX assumptions. Its enforcement path is Binder/AIDL with authenticated calling UID, signature-level permissions, SELinux domains, AppOps/runtime permissions, scoped storage and Android Keystore. The same typed MOMO operation/capability contract should map to native Android controls. Do not weaken verified boot or SELinux to make an adapter work.

## 10. Enablement gate

The executor remains disabled until all of the following are true:
- Authenticated approval identity and broker-only issuance are implemented.
- Actual arguments are canonicalized and hashed by the trusted executor.
- Capability reservation/consumption is atomic with durable dispatch intent.
- Per-task namespace, cgroup, LSM and strict seccomp profiles are enforced.
- Worker identity and operation schemas are validated.
- Adversarial tests pass on both x86_64 and AArch64 QEMU targets.
- Crash, cancellation, duplicate dispatch and unknown-outcome reconciliation tests pass.
- Independent security review has no unresolved critical/high finding.

## 11. What the integration path proved

The adversarial matrix and the worker now run on the real path: an
`ExecutionRequest` goes through `plan_execution`, the plan becomes a
`worker_command`, and a supervisor launches that command inside the namespaces
the profile names. Four defects only surfaced there, none of them visible to a
unit test:

1. `worker_command` passed `mount` where the worker knows the namespace as
   `mnt`, so every real dispatch was refused with "unknown namespace mount".
   The profile vocabulary keeps the readable name and translates in one place.
2. The worker compared its namespaces with `/proc/1/ns`, which inside a pid
   namespace is the same process tree. It refused every sandboxed run. The
   supervisor now records its own inode numbers before it unshares and passes
   them with `--namespace-inodes`; the worker refuses when they are missing, so
   an unverified host fails closed instead of assuming isolation.
3. The worker installed its seccomp filter without `no_new_privs`, which an
   unprivileged process cannot do.
4. `ctypes.util.find_library("seccomp")` was called after the memory and process
   limits were applied, where it can no longer fork its helper and reports
   "libseccomp is not installed". It is resolved once at import.

The operation budgets also assumed a C worker: 32 MiB is not enough for a
Python process to allocate a seccomp filter. The budgets are now 256 MiB.

`enabled_policy` opens execution only when the caller passes the result of the
adversarial matrix; anything else leaves the policy closed.

The worker tests carry the supervisor evidence too, and a missing
`--namespace-inodes` is asserted to be refused.

## 12. Where the worker tests may be skipped

A host can hand out a user namespace and still hide this process's own namespace
links from the worker. The integration tests therefore probe the worker itself
before they run, and the probe result decides what happens next.

The tests place the worker in a user namespace that maps the caller's uid to
itself, so a process inside is neither root nor nobody: an escalation attempt
has something to be refused against, and the workspace stays readable.
`unshare` could only write that map itself from util-linux 2.38 on, so hosts
still on 2.37 (Ubuntu 22.04, RHEL 9) reported "unprivileged user namespaces are
unavailable" and the matrix never ran there. `tests/sandbox_userns.py` writes
the map itself on those hosts and then creates the remaining namespaces before
the exec, because a process that exec'd between the two would lose its
capabilities in the new namespace and every later `unshare` would fail with
EPERM.

Skipping is allowed in one job only: the `validate` job sets `MOMO_ALLOW_SKIP=1`,
and every skipped test prints its own name and the reason. Every other job runs
with the variable unset, where a worker that cannot run is a failure, never a
skip. The `adversarial-sandbox` job also asserts that the self-test artifact
lists no skipped scenario and exactly six blocked ones.

## 13. Cgroup enforcement (implemented 2026-12-14)

A plan carries `max_memory_mb` and `max_processes`. Until a cgroup holds the
process those numbers are a request, not a limit, so `intelligence/execution/`
splits the work in two:

- `cgroups.py` applies the limits, or refuses. `detect()` returns a backend and
  the reason it was chosen, or no backend and the reason there is none.
- `launch.py` composes `sandbox.worker_command` with that backend. `prepare()`
  returns the argv plus the limits, `run()` is the single call that starts the
  process, and no other path starts a worker.

Backend order is fixed:

1. `direct`: create a child cgroup under a parent this process may write, write
   `memory.max`, `memory.swap.max` and `pids.max`, and move the child into it in
   a `preexec_fn`. The child cannot allocate past the limit and the kernel kills
   it when it tries; forking past `pids.max` fails with EAGAIN.
2. `systemd`: start the child in a transient scope with `MemoryMax` and
   `TasksMax` properties.
3. No backend: the operation is refused with `CgroupUnavailable`. There is no
   run without limits, and no "cgroup v2 present" shortcut.

`systemd-run` is the CI path, not the product path. The MOMO image is
Buildroot and may carry no systemd at all, which is why the direct backend is
tried first and why the refusal is explicit rather than a silent fallback.

A backend is accepted only after it proves it applies the limit, never after it
merely accepts the request:

- the direct backend creates a probe cgroup under each candidate parent and
  requires `memory.max` and `pids.max` to exist there and be writable, then
  reads every limit back after writing it, so a limit that did not stick refuses
  the run;
- the systemd backend starts a scope with `MemoryMax` and reads `memory.max`
  from inside it, requiring the value it asked for.

That second check exists because of a real failure: GitHub's `ubuntu-24.04`
runner accepts `systemd-run --user --scope --property=MemoryMax=64M` with exit
status 0 and then lets the process allocate 256 MiB. Accepting the request was
worth nothing; only reading the applied value caught it.

`candidate_parents()` looks for a parent in this order: `MOMO_CGROUP_ROOT`, then
`/sys/fs/cgroup/momo` (a subtree delegated to MOMO at boot), then the process's
own cgroup, then the cgroup root. The adversarial CI job provisions
`/sys/fs/cgroup/momo-ci` with `sudo` and points `MOMO_CGROUP_ROOT` at it, so the
job exercises the direct backend, which is the product path.

The tests measure application, not configuration. On a host with a backend,
`tests/test_cgroups.py` allocates 256 MiB under a 64 MiB limit and asserts the
process died without printing that it allocated, and forks past an 8-process
limit and asserts the refusal. On a host without one, those tests fail unless
`MOMO_ALLOW_SKIP=1`, which only the `validate` job sets; the
`adversarial-sandbox` job runs them with the variable unset and with the
delegated cgroup in place, so the limits are proven on the direct backend there.
