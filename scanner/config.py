from __future__ import annotations

import os
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_CLASSIFICATIONS = {"PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"}
_PRIMARY_CONFIG = ".engineering-intelligence.toml"
_LEGACY_CONFIG = ".semantic-context.toml"


def _git(root: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _normalise_remote(remote: str, fallback: str) -> str:
    if not remote:
        return fallback
    value = remote.strip()
    value = re.sub(r"\.git$", "", value)
    if value.startswith("git@") and ":" in value:
        value = value.split(":", 1)[1]
    elif "://" in value:
        value = value.split("://", 1)[1]
        value = value.split("/", 1)[1] if "/" in value else value
    return value.strip("/") or fallback


@dataclass(slots=True)
class RepositoryConfig:
    root: Path
    repository_id: str
    owner: str = "unknown"
    classification: str = "CONFIDENTIAL"
    allowed_groups: list[str] = field(default_factory=list)
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    max_file_bytes: int = 1_000_000
    max_files: int = 100_000
    max_total_bytes: int = 500_000_000
    max_chunk_chars: int = 24_000
    recent_commits: int = 100
    jira_projects: list[str] = field(default_factory=list)
    confluence_page_ids: list[str] = field(default_factory=list)
    confluence_space_keys: list[str] = field(default_factory=list)
    servicenow_incident_ids: list[str] = field(default_factory=list)
    servicenow_incident_prefixes: list[str] = field(default_factory=list)
    endpoint: str = ""

    @property
    def config_path(self) -> Path:
        return self.root / _PRIMARY_CONFIG


def discover_root(start: str | Path = ".") -> Path:
    path = Path(start).expanduser().resolve()
    if path.is_file():
        path = path.parent
    git_root = _git(path, "rev-parse", "--show-toplevel")
    return Path(git_root).resolve() if git_root else path


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    value = data.get(name, {})
    return value if isinstance(value, dict) else {}


def load_config(start: str | Path = ".") -> RepositoryConfig:
    root = discover_root(start)
    primary = root / _PRIMARY_CONFIG
    legacy = root / _LEGACY_CONFIG
    path = primary if primary.exists() or not legacy.exists() else legacy
    data: dict[str, Any] = {}
    if path.exists():
        with path.open("rb") as handle:
            data = tomllib.load(handle)

    repo = _section(data, "repository")
    scan = _section(data, "scan")
    remote = _section(data, "remote")
    publish = _section(data, "publish")
    remote_url = _git(root, "remote", "get-url", "origin")
    default_id = _normalise_remote(remote_url, root.name)
    classification = str(repo.get("classification", "CONFIDENTIAL")).upper()
    if classification not in _CLASSIFICATIONS:
        raise ValueError(f"Unsupported classification: {classification}")

    return RepositoryConfig(
        root=root,
        repository_id=str(repo.get("id") or default_id),
        owner=str(repo.get("owner", "unknown")),
        classification=classification,
        allowed_groups=[str(v) for v in repo.get("allowed_groups", [])],
        include=[str(v) for v in scan.get("include", [])],
        exclude=[str(v) for v in scan.get("exclude", [])],
        max_file_bytes=int(scan.get("max_file_bytes", 1_000_000)),
        max_files=int(scan.get("max_files", 100_000)),
        max_total_bytes=int(scan.get("max_total_bytes", 500_000_000)),
        max_chunk_chars=int(scan.get("max_chunk_chars", 24_000)),
        recent_commits=int(scan.get("recent_commits", 100)),
        jira_projects=[str(v) for v in remote.get("jira_projects", [])],
        confluence_page_ids=[str(v) for v in remote.get("confluence_page_ids", [])],
        confluence_space_keys=[str(v) for v in remote.get("confluence_space_keys", [])],
        servicenow_incident_ids=[str(v) for v in remote.get("servicenow_incident_ids", [])],
        servicenow_incident_prefixes=[
            str(v).upper() for v in remote.get("servicenow_incident_prefixes", [])
        ],
        endpoint=str(publish.get("endpoint") or os.getenv("CONTEXT_ENGINE_ENDPOINT", "")),
    )


def write_default_config(start: str | Path = ".", force: bool = False) -> Path:
    config = load_config(start)
    path = config.config_path
    if path.exists() and not force:
        return path
    content = f'''# Repository metadata attached to every context fragment.
[repository]
id = "{config.repository_id}"
owner = "unknown"
classification = "CONFIDENTIAL"
allowed_groups = []

# The scanner uses git's own tracked/untracked file list, so .gitignore is respected.
[scan]
include = []
exclude = ["**/node_modules/**", "**/vendor/**", "**/.venv/**", "**/dist/**", "**/build/**"]
max_file_bytes = 1000000
max_files = 100000
max_total_bytes = 500000000
max_chunk_chars = 24000
recent_commits = 100

# These references are queued for centrally managed REST/API crawling. Credentials do
# not live in this repository or on developer machines.
[remote]
jira_projects = []
confluence_page_ids = []
confluence_space_keys = []
servicenow_incident_ids = []
servicenow_incident_prefixes = []

[publish]
endpoint = ""
'''
    path.write_text(content, encoding="utf-8")
    return path
