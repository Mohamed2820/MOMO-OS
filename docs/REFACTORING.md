# MOMO OS — Refactoring Record

**Branch:** `refactor/baseline`
**Scope:** repository structure and maintainability only. No product behaviour, no
security policy and no test expectations were changed. Every slice was verified
with the full suite before it was committed.

## Baseline

| Measure | Before | After |
|---|---|---|
| Automated tests | 219 passed (85 subtests) | 219 passed (83 subtests) |
| Hand-copied runtime modules | 9 files, 2,538 lines | 0 (generated at build time) |
| Lint gate | none | `ruff check .` clean, enforced in CI |
| Packaging metadata | none (`sys.path` imports) | `pyproject.toml`, real packages |
| `intelligence/autonomy/agent_runtime.py` | 719 lines | 578 lines |
| `intelligence/execution/step_journal.py` | 632 lines | 604 lines |

The two subtests that disappeared were the byte-parity assertions replaced by
generation tests in slice 1; no test coverage was dropped.

## Slices

1. **Project baseline** — `pyproject.toml` (setuptools metadata, pytest and ruff
   configuration), `__init__.py` for `intelligence/`, `intelligence/runtime/`,
   `intelligence/providers/` and `platform_adapters/`, `.gitignore`, ruff autofixes
   across the tree (import order, unused imports, `capture_output`, dead locals),
   CI runs ruff and the overlay check, `docs/CONTRIBUTING.md` documents the local
   commands. 47 files, +246/−79.
2. **Single source of truth for the runtime mirror** — the nine modules copied by
   hand into `board/momo/rootfs-overlay/` are gone. `tools/sync_overlay.py`
   generates them from `intelligence/`; the image workflows run it before
   configuring Buildroot and CI runs it before the tests. The parity tests became
   generation tests plus a guard that the mirror is never tracked again.
   21 files, +57/−2,538.
3. **Step journal model** — `step_journal_models.py` holds `StepExecutionStatus`,
   `StepExecution`, `StepExecutionEvent` and `StepExecutionNotFoundError`;
   `step_journal.py` keeps `StepExecutionJournal` and re-exports the types so every
   existing import path still works.
4. **Agent tools** — `agent_tools.py` holds the working-tree helpers (git plumbing,
   safe file access, repo listing/search/read, the fixed test command, patch
   validation). `agent_runtime.py` imports them.
5. **Agent prompts** — `agent_prompts.py` holds `SYSTEM_PROMPT` and
   `build_worker_prompt(...)`. `run_agent_cycle` composes its messages from it.

## Rule applied to every slice

A helper that a test patches by name stays in its original module. The runtime
keeps `_request_json`, `_github_get`, `_recent_ci_runs`, `_ci_run_jobs` and
`load_memory`; only unpatched seams moved. If a split would have required editing a
test, the split was wrong, not the test.

## Next

- Central provider/model configuration with one ordered default and fallback chain;
  no keys in code, environment variable names only.
- Documentation alignment (`README.md`, `docs/ENGINEERING_STATUS.md`) with the
  numbers above.
- Branch and pull-request cleanup: needs the repository owner's explicit approval.
