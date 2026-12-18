# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""Repository tools used by the MOMO CELL agent runtime.

Deliberately free of provider/model concerns: these helpers read the working
tree, run the fixed test command and validate patches.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path, PurePosixPath

from intelligence.autonomy.policy import WorkerError, _allowed

MAX_READ_BYTES = 24000


def _git(root: Path, *args: str):
    return subprocess.run(["git", "-C", str(root), *args], text=True,
                          capture_output=True, timeout=30, check=False)


def _tracked(root: Path) -> list[str]:
    result = _git(root, "ls-files", "-z")
    if result.returncode:
        raise WorkerError("Could not enumerate tracked repository files")
    return [item for item in result.stdout.split("\x00") if item]


def _safe_file(root: Path, relative: str, tracked: list[str] | None = None) -> Path:
    if not _allowed(relative):
        raise WorkerError("Path is outside the repository read policy")
    known = tracked if tracked is not None else _tracked(root)
    if relative not in known:
        raise WorkerError("Only tracked repository files may be read")
    target = root
    for part in PurePosixPath(relative).parts:
        target = target / part
        if target.is_symlink():
            raise WorkerError("Symlink traversal is not permitted")
    if not target.is_file():
        raise WorkerError("Requested path is not a regular file")
    return target


def _list_files(root: Path, prefix: str) -> dict:
    if not isinstance(prefix, str) or len(prefix) > 160 or ".." in prefix or "\\" in prefix:
        raise WorkerError("Invalid repository path prefix")
    files = [p for p in _tracked(root) if _allowed(p) and p.startswith(prefix)]
    return {"count": len(files), "files": files[:160], "truncated": len(files) > 160}


def _search_repo(root: Path, query: str) -> dict:
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 120:
        raise WorkerError("Search query must contain 2 to 120 characters")
    needle, matches, scanned = query.casefold(), [], 0
    tracked = _tracked(root)
    for relative in tracked:
        if not _allowed(relative):
            continue
        scanned += 1
        if scanned > 300:
            break
        try:
            data = _safe_file(root, relative, tracked).read_bytes()
            if len(data) > 100000:
                continue
            lines = data.decode("utf-8").splitlines()
        except (WorkerError, OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(lines, 1):
            if needle in line.casefold():
                matches.append({"path": relative, "line": number, "excerpt": line.strip()[:360]})
                if len(matches) >= 12:
                    return {"matches": matches, "files_scanned": scanned, "truncated": True}
    return {"matches": matches, "files_scanned": scanned, "truncated": scanned > 300}


def _read_file(root: Path, relative: str) -> dict:
    data = _safe_file(root, relative).read_bytes()
    if len(data) > MAX_READ_BYTES:
        raise WorkerError("File exceeds bounded read size")
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WorkerError("Binary or non-UTF-8 files cannot be read") from exc
    return {"path": relative, "bytes": len(data), "content": content}


def run_fixed_tests(root: Path) -> dict:
    commands = [
        ["python3", "-m", "unittest", "discover", "-s", "tests", "-p", "test_momo_*.py", "-v"],
        ["python3", "-m", "py_compile", "intelligence/autonomy/runner.py",
         "intelligence/autonomy/task_assignment.py", "intelligence/autonomy/agent_runtime.py", "intelligence/autonomy/evaluation.py"],
        ["git", "diff", "--check"],
    ]
    results, passed = [], True
    for command in commands:
        try:
            result = subprocess.run(command, cwd=root, text=True, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=180, check=False)
            ok = result.returncode == 0
            results.append({"command": command, "passed": ok, "exit_code": result.returncode,
                            "output": result.stdout[-5000:]})
            passed = passed and ok
            if not ok:
                break
        except (OSError, subprocess.TimeoutExpired) as exc:
            results.append({"command": command, "passed": False, "error": type(exc).__name__})
            passed = False
            break
    return {"passed": passed, "results": results}


def _validate_patch(root: Path, patch: str, task: dict, validator) -> dict:
    if not isinstance(patch, str) or not patch.strip():
        raise WorkerError("Patch is empty")
    validator(patch, root, set(task["files_in_scope"]))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".patch", delete=False) as handle:
            handle.write(patch)
            temporary = handle.name
        result = _git(root, "apply", "--check", temporary)
        if result.returncode:
            raise WorkerError("git apply --check rejected the patch: " + result.stderr[-1000:])
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
    return {"valid": True, "files_in_scope": sorted(set(task["files_in_scope"]))}
