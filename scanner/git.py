from __future__ import annotations

import re
import subprocess
from pathlib import Path

_TICKET_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,15}-\d+\b")


class GitError(RuntimeError):
    pass


def run_git(root: Path, *args: str, timeout: int = 30, check: bool = False) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=check,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        if check:
            raise GitError(str(exc)) from exc
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def is_repository(root: Path) -> bool:
    return run_git(root, "rev-parse", "--is-inside-work-tree") == "true"


def list_repository_files(root: Path) -> list[str]:
    if not is_repository(root):
        return [
            str(path.relative_to(root)).replace("\\", "/")
            for path in root.rglob("*")
            if path.is_file() and ".git" not in path.parts
        ]
    tracked = run_git(root, "ls-files", "-z")
    untracked = run_git(root, "ls-files", "--others", "--exclude-standard", "-z")
    values = [item for item in (tracked + "\0" + untracked).split("\0") if item]
    return sorted(dict.fromkeys(values))


def repository_metadata(root: Path, recent_limit: int = 100) -> dict:
    log_format = "%H%x1f%an%x1f%aI%x1f%s%x1e"
    raw_log = run_git(root, "log", f"-{recent_limit}", f"--pretty=format:{log_format}")
    commits: list[dict] = []
    for record in raw_log.split("\x1e"):
        fields = record.strip().split("\x1f")
        if len(fields) == 4:
            commits.append(
                {"sha": fields[0], "author": fields[1], "timestamp": fields[2], "subject": fields[3]}
            )
    subjects = "\n".join(item["subject"] for item in commits)
    deny = {"SHA", "UTF", "ISO", "RFC", "HTTP", "HTTPS", "TLS", "AES", "RSA"}
    tickets = sorted(
        key for key in set(_TICKET_RE.findall(subjects))
        if key.split("-", 1)[0] not in deny
    )
    return {
        "branch": run_git(root, "branch", "--show-current") or "detached",
        "commit": run_git(root, "rev-parse", "HEAD") or "unversioned",
        "remote_url": run_git(root, "remote", "get-url", "origin"),
        "dirty": bool(run_git(root, "status", "--porcelain")),
        "commits": commits,
        "ticket_keys": tickets,
    }


def changed_files(root: Path, base_ref: str | None = None) -> set[str]:
    values: set[str] = set()
    if not is_repository(root):
        return values
    if base_ref:
        merge_base = run_git(root, "merge-base", "HEAD", base_ref)
        if merge_base:
            values.update(run_git(root, "diff", "--name-only", f"{merge_base}...HEAD").splitlines())
    values.update(run_git(root, "diff", "--name-only").splitlines())
    values.update(run_git(root, "diff", "--cached", "--name-only").splitlines())
    values.update(run_git(root, "ls-files", "--others", "--exclude-standard").splitlines())
    return {value.strip().replace("\\", "/") for value in values if value.strip()}


def extract_ticket_keys(text: str) -> set[str]:
    return set(_TICKET_RE.findall(text))
