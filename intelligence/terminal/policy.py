# © 2026 Mohamed Hisham. All rights reserved. See LICENSE.
"""What the terminal runs, what it refuses, and what waits for a person's yes.

The shell is confined by its working folder and by the resource limits it runs
under. This module decides per command, before anything runs:

- ``refuse``: commands that would change the machine itself, such as privilege,
  mounts, kernels, whole-disk writes or power. No approval changes that.
- ``approval``: commands that reach the network, or that would read or write
  anything outside the working folder. They wait for the person to say yes in
  the interface; the intelligence layer has no way to say it for them.
- ``allow``: everything else, run inside the working folder.

The decision reads the command as text: executable names, arguments, paths and
redirections. It is a policy and not a kernel boundary, so it fails towards
asking: a command it cannot parse, a construct it does not know, or a path it
cannot place is an approval, never a silent run.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

ALLOW = "allow"
APPROVAL = "approval"
REFUSE = "refuse"

_RANK = {ALLOW: 0, APPROVAL: 1, REFUSE: 2}

MAX_COMMAND = 4096

# Commands that change the machine rather than work inside the folder. The
# terminal never runs these, with or without an approval.
PRIVILEGED = frozenset({
    "sudo", "su", "doas", "pkexec", "chroot", "mount", "umount", "pivot_root",
    "insmod", "rmmod", "modprobe", "kexec", "sysctl", "swapon", "swapoff",
    "mkfs", "mkfs.ext2", "mkfs.ext4", "mkfs.vfat", "fdisk", "sfdisk", "parted",
    "dd", "shutdown", "reboot", "halt", "poweroff", "telinit", "init",
    "systemctl", "service", "iptables", "ip6tables", "nft", "setcap", "setfacl",
    "passwd", "chpasswd", "useradd", "usermod", "userdel", "groupadd", "visudo",
    "crontab", "ldconfig",
})

# Commands that reach the network, or that install software. Each one needs a
# yes from the person before it runs.
NETWORK = frozenset({
    "curl", "wget", "nc", "ncat", "netcat", "telnet", "ssh", "scp", "sftp",
    "ftp", "rsync", "ping", "ping6", "traceroute", "tracepath", "dig",
    "nslookup", "host", "whois", "nmap", "socat", "aria2c", "http", "https",
    "pip", "pip3", "pipx", "npm", "npx", "yarn", "pnpm", "gem", "cargo", "go",
    "apt", "apt-get", "aptitude", "dnf", "yum", "zypper", "pacman", "snap",
    "flatpak", "docker", "podman", "kubectl", "gh", "aws", "gcloud", "az",
})

# ``git`` is local for these subcommands and network for the rest.
GIT_LOCAL = frozenset({"status", "log", "diff", "show", "branch", "rev-parse",
                       "describe", "blame", "grep", "ls-files", "shortlog"})

INTERPRETERS = frozenset({"sh", "bash", "dash", "zsh", "ash", "ksh", "python",
                          "python3", "perl", "ruby", "node", "php", "lua", "tclsh"})

_PATHY = re.compile(r"(/|^\.\.?$|^~)")
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_REDIRECT = re.compile(r"(?:^|\s)(?:\d?>>?|&>)\s*([^\s;|&]+)")
_SENTINEL = re.compile(r"\x1eMOMO:(\d*)\x1e")


@dataclass(frozen=True)
class Verdict:
    """What should happen to one command, and why."""

    decision: str
    category: str
    reason: str
    command: str

    @property
    def runs(self) -> bool:
        return self.decision == ALLOW

    @property
    def needs_approval(self) -> bool:
        return self.decision == APPROVAL

    def as_json(self) -> dict[str, object]:
        return {"decision": self.decision, "category": self.category,
                "reason": self.reason, "command": self.command}


def classify(command: str, workspace: Path) -> Verdict:
    """Decide what happens to ``command`` before any shell sees it."""
    text = (command or "").strip()
    if not text:
        return Verdict(REFUSE, "empty", "there is no command to run", text)
    if len(text) > MAX_COMMAND:
        return Verdict(REFUSE, "too_long",
                       f"a command longer than {MAX_COMMAND} characters is refused", text)
    if any(character < " " and character not in "\n\t" for character in text) or "\x7f" in text:
        return Verdict(REFUSE, "control_characters", "the command carries control characters", text)
    root = Path(workspace).expanduser().resolve()
    worst = Verdict(ALLOW, "inside", "runs inside the working folder", text)
    for segment in _segments(text):
        verdict = _classify_segment(segment, root)
        if _RANK[verdict.decision] > _RANK[worst.decision]:
            worst = verdict
        if worst.decision == REFUSE:
            break
    return worst


def _segments(text: str) -> list[str]:
    """Split on the shell's separators, ignoring the ones inside quotes."""
    parts: list[str] = []
    current: list[str] = []
    quote = ""
    index = 0
    while index < len(text):
        character = text[index]
        if quote:
            current.append(character)
            if character == quote:
                quote = ""
            index += 1
            continue
        if character in "'\"":
            quote = character
            current.append(character)
            index += 1
            continue
        if character == "\\" and index + 1 < len(text):
            current.append(text[index:index + 2])
            index += 2
            continue
        if character in ";|&\n":
            doubled = index + 1 < len(text) and text[index + 1] == character and character in "&|"
            parts.append("".join(current))
            current = []
            index += 2 if doubled else 1
            continue
        current.append(character)
        index += 1
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _inside(token: str, root: Path) -> bool:
    """Is this path token inside the working folder, once resolved?"""
    raw = token.split("=", 1)[1] if token.startswith("-") and "=" in token else token
    if raw.startswith("~"):
        raw = "." + raw[1:]
    candidate = Path(raw)
    try:
        target = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    except (OSError, RuntimeError):
        return False
    try:
        target.relative_to(root)
    except ValueError:
        return False
    return True


def _looks_like_path(token: str) -> bool:
    if not token or token.startswith("-"):
        return False
    if token.startswith("-") and "=" in token:
        token = token.split("=", 1)[1]
    return bool(_PATHY.search(token))


def _classify_segment(segment: str, root: Path) -> Verdict:
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        return Verdict(APPROVAL, "unreadable",
                       "this command cannot be read with certainty", segment)
    if not tokens:
        return Verdict(ALLOW, "inside", "runs inside the working folder", segment)
    for target in _REDIRECT.findall(segment):
        if not _inside(target, root):
            return Verdict(APPROVAL, "outside_workspace",
                           f"writing to {target} is outside the working folder", segment)
    index = 0
    while index < len(tokens) and _ASSIGNMENT.fullmatch(tokens[index]):
        index += 1
    if index >= len(tokens):
        return Verdict(ALLOW, "assignment", "sets a variable for one command", segment)
    name = Path(tokens[index]).name
    arguments = tokens[index + 1:]
    if name in PRIVILEGED:
        return Verdict(REFUSE, "privileged",
                       f"{name} changes the machine itself and the terminal never runs it", segment)
    if name == "git":
        subcommand = next((item for item in arguments if not item.startswith("-")), "")
        if subcommand not in GIT_LOCAL:
            return Verdict(APPROVAL, "network", "git outside a local subcommand reaches the network",
                           segment)
    elif name in NETWORK:
        return Verdict(APPROVAL, "network", f"{name} reaches the network", segment)
    if name in INTERPRETERS:
        script = _inline_script(arguments)
        if script is None:
            return Verdict(APPROVAL, "interpreter",
                           f"{name} can do anything, so it needs a yes", segment)
        for reached in _names_in(script, PRIVILEGED):
            return Verdict(REFUSE, "privileged",
                           f"{name} -c: {reached} changes the machine itself", segment)
        for reached in _names_in(script, NETWORK):
            return Verdict(APPROVAL, "network",
                           f"{name} -c: {reached} reaches the network", segment)
        inner = classify(script, root)
        if inner.decision != ALLOW:
            return Verdict(inner.decision, inner.category, f"{name} -c: {inner.reason}", segment)
    if name == "rm":
        targets = [item for item in arguments if not item.startswith("-")]
        recursive = any(item in {"-r", "-R", "-rf", "-fr", "--recursive"} for item in arguments)
        if recursive and any(item in {"/", "*", ".", "..", "~"} for item in targets):
            return Verdict(REFUSE, "destructive",
                           "removing the whole folder or the root is refused", segment)
    for token in tokens:
        if _looks_like_path(token) and not _inside(token, root):
            return Verdict(APPROVAL, "outside_workspace",
                           f"{token} is outside the working folder", segment)
    return Verdict(ALLOW, "inside", "runs inside the working folder", segment)


def _names_in(text: str, names: frozenset[str]):
    """Which of these commands the text names, read conservatively."""
    for name in sorted(names):
        if re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", text):
            yield name


def _inline_script(arguments: list[str]) -> str | None:
    """The script an interpreter was handed with -c, when it has one."""
    for position, item in enumerate(arguments):
        if item == "-c" and position + 1 < len(arguments):
            return arguments[position + 1]
        if item.startswith("-c") and len(item) > 2:
            return item[2:]
    return None


__all__ = ["ALLOW", "APPROVAL", "REFUSE", "Verdict", "classify", "GIT_LOCAL",
           "INTERPRETERS", "MAX_COMMAND", "NETWORK", "PRIVILEGED"]
