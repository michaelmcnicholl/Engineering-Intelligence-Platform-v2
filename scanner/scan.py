from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from engineering_intelligence import __version__
from engineering_intelligence.scanner.config import RepositoryConfig
from engineering_intelligence.scanner.extractors import Chunk, ResourceEdge, extract, language_for
from engineering_intelligence.scanner.git import (
    extract_ticket_keys,
    list_repository_files,
    repository_metadata,
)
from engineering_intelligence.scanner.memory_extractors import (
    extract_memory_candidates,
    repository_profile_candidate,
)
from engineering_intelligence.scanner.redaction import redact, sensitive_path

_BUILTIN_EXCLUDES = [
    ".git/**", "**/.git/**", "node_modules/**", "**/node_modules/**", "vendor/**",
    "**/vendor/**", ".venv/**", "**/.venv/**",
    "**/venv/**", "**/__pycache__/**", "**/.pytest_cache/**", "**/.mypy_cache/**",
    ".idea/**", "**/.idea/**", ".vscode/**", "**/.vscode/**",
    ".engineering-intelligence-cache/**", "**/.engineering-intelligence-cache/**",
    ".semantic-context-cache/**", "**/.semantic-context-cache/**", "dist/**", "**/dist/**",
    "build/**", "**/build/**", "target/**", "**/target/**",
    "**/*.min.js", "**/*.map", "**/*.lock", "**/package-lock.json", "**/yarn.lock",
    "**/pnpm-lock.yaml", "**/*.png", "**/*.jpg", "**/*.jpeg", "**/*.gif", "**/*.pdf",
    "**/*.zip", "**/*.jar", "**/*.war", "**/*.class", "**/*.dll", "**/*.exe",
]
_ALWAYS_INCLUDE = {
    "README.md", "CONTEXT.md", "CODEOWNERS", ".gitlab-ci.yml", "Dockerfile", "Makefile",
    "package.json", "pyproject.toml", "pom.xml", "build.gradle", "settings.gradle",
    "go.mod", "Cargo.toml", "openapi.json", "openapi.yaml", "openapi.yml",
}


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch("/" + path, pattern) for pattern in patterns)


def _is_binary(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            sample = handle.read(8192)
    except OSError:
        return True
    return b"\x00" in sample


def _state_dir(root: Path) -> Path:
    override = os.getenv("CONTEXT_ENGINE_STATE_DIR", "").strip()
    if override:
        path = Path(override).expanduser()
        return path.resolve() if path.is_absolute() else (root / path).resolve()
    git_dir = root / ".git"
    if git_dir.is_dir():
        primary = git_dir / "engineering-intelligence"
        legacy = git_dir / "semantic-context"
    else:
        primary = root / ".engineering-intelligence-cache"
        legacy = root / ".semantic-context-cache"
    return legacy if legacy.exists() and not primary.exists() else primary


@contextmanager
def scan_lock(root: Path) -> Iterator[None]:
    state_dir = _state_dir(root)
    state_dir.mkdir(parents=True, exist_ok=True)
    lock = state_dir / "scan.lock"
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        try:
            age = time.time() - lock.stat().st_mtime
        except OSError:
            age = 0
        if age > 3600:
            lock.unlink(missing_ok=True)
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        else:
            raise RuntimeError(f"A context scan is already running: {lock}") from exc
    try:
        os.write(descriptor, str(os.getpid()).encode())
        os.close(descriptor)
        yield
    finally:
        lock.unlink(missing_ok=True)


class RepositoryScanner:
    def __init__(self, config: RepositoryConfig):
        self.config = config
        self.state_path = _state_dir(config.root) / "state.json"
        self.pending_state: dict | None = None

    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"files": {}, "resources_by_path": {}, "memory_candidates_by_path": {}}

    def persist_state(self) -> None:
        if self.pending_state is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.pending_state, sort_keys=True, indent=2), encoding="utf-8")
        temp.replace(self.state_path)

    def _selected_files(self) -> list[str]:
        paths = list_repository_files(self.config.root)
        selected: list[str] = []
        excludes = _BUILTIN_EXCLUDES + self.config.exclude
        for path in paths:
            normal = path.replace("\\", "/").lstrip("./")
            if normal.rsplit("/", 1)[-1] in _ALWAYS_INCLUDE:
                selected.append(normal)
                continue
            if self.config.include and not _matches(normal, self.config.include):
                continue
            if _matches(normal, excludes):
                continue
            selected.append(normal)
        return selected

    def scan(self, full: bool = False) -> dict:
        with scan_lock(self.config.root):
            return self._scan_unlocked(full=full)

    def _scan_unlocked(self, full: bool) -> dict:
        state = self._load_state()
        previous_files: dict[str, object] = state.get("files", {})
        previous_resources: dict[str, list[str]] = state.get("resources_by_path", {})
        previous_memory_candidates: dict[str, list[dict]] = state.get("memory_candidates_by_path", {})
        git = repository_metadata(self.config.root, self.config.recent_commits)
        paths = self._selected_files()
        if len(paths) > self.config.max_files:
            raise RuntimeError(f"Repository has {len(paths)} eligible files; limit is {self.config.max_files}")

        chunks: list[dict] = []
        edges: list[dict] = []
        skipped: list[dict] = []
        redaction_counts: Counter[str] = Counter()
        current_files: dict[str, str] = {}
        resources_by_path: dict[str, list[str]] = {}
        memory_candidates: list[dict] = []
        memory_candidates_by_path: dict[str, list[dict]] = {}
        ticket_keys = set(git.get("ticket_keys", []))
        confluence_page_ids = set(self.config.confluence_page_ids)
        servicenow_incident_ids = {value.upper() for value in self.config.servicenow_incident_ids}
        total_bytes = 0

        for relative in paths:
            absolute = self.config.root / relative
            try:
                file_stat = absolute.stat()
                size = file_stat.st_size
            except OSError as exc:
                skipped.append({"path": relative, "reason": f"stat_failed:{exc.__class__.__name__}"})
                continue
            total_bytes += size
            if total_bytes > self.config.max_total_bytes:
                raise RuntimeError(f"Eligible files exceed repository byte limit {self.config.max_total_bytes}")
            if sensitive_path(relative):
                skipped.append({"path": relative, "reason": "sensitive_path"})
                continue
            previous = previous_files.get(relative)
            if (
                not full
                and isinstance(previous, dict)
                and previous.get("size") == size
                and previous.get("mtime_ns") == file_stat.st_mtime_ns
            ):
                current_files[relative] = previous
                resources_by_path[relative] = previous_resources.get(relative, [])
                prior_candidates = previous_memory_candidates.get(relative, [])
                memory_candidates.extend(prior_candidates)
                memory_candidates_by_path[relative] = prior_candidates
                continue
            if size > self.config.max_file_bytes:
                skipped.append({"path": relative, "reason": "file_too_large", "bytes": size})
                continue
            if _is_binary(absolute):
                skipped.append({"path": relative, "reason": "binary"})
                continue
            try:
                raw = absolute.read_bytes()
                file_hash = hashlib.sha256(raw).hexdigest()
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                try:
                    text = raw.decode("utf-8", errors="replace")
                except Exception:
                    skipped.append({"path": relative, "reason": "decode_failed"})
                    continue
            except OSError as exc:
                skipped.append({"path": relative, "reason": f"read_failed:{exc.__class__.__name__}"})
                continue

            current_record = {
                "hash": file_hash,
                "size": size,
                "mtime_ns": file_stat.st_mtime_ns,
            }
            current_files[relative] = current_record
            previous_hash = previous.get("hash") if isinstance(previous, dict) else previous
            if not full and previous_hash == file_hash:
                resources_by_path[relative] = previous_resources.get(relative, [])
                prior_candidates = previous_memory_candidates.get(relative, [])
                memory_candidates.extend(prior_candidates)
                memory_candidates_by_path[relative] = prior_candidates
                continue

            file_chunks, file_edges = extract(
                self.config.repository_id,
                relative,
                text,
                self.config.max_chunk_chars,
            )
            file_resource_id = f"repo:{self.config.repository_id}:{relative}"
            if not any(chunk.resource_id == file_resource_id for chunk in file_chunks):
                file_metadata = json.dumps(
                    {
                        "path": relative,
                        "language": language_for(relative),
                        "bytes": size,
                        "content_hash": file_hash,
                    },
                    indent=2,
                )
                file_chunks.insert(
                    0,
                    Chunk(
                        resource_id=file_resource_id,
                        path=relative,
                        title=f"File: {relative}",
                        kind="file",
                        language=language_for(relative),
                        content=file_metadata,
                        start_line=1,
                        end_line=1,
                        content_hash=hashlib.sha256(file_metadata.encode()).hexdigest(),
                    ),
                )
            existing_edge_targets = {
                (edge.from_resource_id, edge.to_resource_id) for edge in file_edges
            }
            for chunk in file_chunks:
                if chunk.resource_id != file_resource_id and (
                    file_resource_id, chunk.resource_id
                ) not in existing_edge_targets:
                    file_edges.append(
                        ResourceEdge(file_resource_id, "CONTAINS", chunk.resource_id, "DECLARED")
                    )
            path_resources: list[str] = []
            for chunk in file_chunks:
                cleaned, findings = redact(chunk.content)
                redaction_counts.update(findings)
                chunk.content = cleaned
                chunk.redactions = findings
                chunk.content_hash = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
                payload = chunk.to_dict()
                payload.update(
                    {
                        "classification": self.config.classification,
                        "allowed_groups": self.config.allowed_groups,
                        "repository_id": self.config.repository_id,
                        "revision": git["commit"],
                        "authoritative": True,
                    }
                )
                chunks.append(payload)
                path_resources.append(chunk.resource_id)
                discovered = extract_ticket_keys(cleaned)
                if self.config.jira_projects:
                    allowed_prefixes = {value.upper() for value in self.config.jira_projects}
                    ticket_keys.update(
                        key for key in discovered if key.split("-", 1)[0] in allowed_prefixes
                    )
                else:
                    ticket_keys.update(_extract_jira_url_keys(cleaned))
                confluence_page_ids.update(_extract_confluence_ids(cleaned))
                servicenow_incident_ids.update(
                    _extract_servicenow_incidents(
                        cleaned, self.config.servicenow_incident_prefixes
                    )
                )
            resources_by_path[relative] = path_resources
            file_memory_candidates = extract_memory_candidates(
                self.config.repository_id,
                relative,
                text,
                resource_id=file_resource_id,
                revision=git["commit"],
                owner=self.config.owner,
            )
            memory_candidates.extend(file_memory_candidates)
            memory_candidates_by_path[relative] = file_memory_candidates
            edges.extend(edge.to_dict() for edge in file_edges)

        edges = _link_repository_graph(chunks, edges)

        deleted_paths = sorted(set(previous_files) - set(current_files))
        deleted_resources_set = {
            resource
            for path in deleted_paths
            for resource in previous_resources.get(path, [])
        }
        for path, prior in previous_resources.items():
            if path in resources_by_path:
                deleted_resources_set.update(set(prior) - set(resources_by_path[path]))
        deleted_resources = sorted(deleted_resources_set)
        deleted_memory_keys = sorted(
            {
                str(candidate.get("memory_key"))
                for path in deleted_paths
                for candidate in previous_memory_candidates.get(path, [])
                if candidate.get("memory_key")
            }
            | {
                str(candidate.get("memory_key"))
                for path, prior in previous_memory_candidates.items()
                if path in memory_candidates_by_path
                for candidate in prior
                if candidate.get("memory_key")
                and candidate.get("memory_key")
                not in {item.get("memory_key") for item in memory_candidates_by_path[path]}
            }
        )

        repo_summary = {
            "repository_id": self.config.repository_id,
            "owner": self.config.owner,
            "classification": self.config.classification,
            "allowed_groups": self.config.allowed_groups,
            "root_name": self.config.root.name,
            "branch": git["branch"],
            "commit": git["commit"],
            "remote_url": git["remote_url"],
            "dirty": git["dirty"],
            "recent_commits": git["commits"],
            "languages": dict(Counter(language_for(path) for path in paths)),
        }
        repo_content = json.dumps(repo_summary, indent=2, ensure_ascii=False)
        repo_resource = f"repo:{self.config.repository_id}"
        chunks.insert(
            0,
            {
                "resource_id": repo_resource,
                "path": "",
                "title": f"Repository overview: {self.config.repository_id}",
                "kind": "repository",
                "language": "metadata",
                "content": repo_content,
                "start_line": 1,
                "end_line": repo_content.count("\n") + 1,
                "symbols": [],
                "tags": ["repository", git["branch"], *sorted(ticket_keys)],
                "content_hash": hashlib.sha256(repo_content.encode()).hexdigest(),
                "redactions": {},
                "classification": self.config.classification,
                "allowed_groups": self.config.allowed_groups,
                "repository_id": self.config.repository_id,
                "revision": git["commit"],
                "authoritative": True,
            },
        )
        memory_candidates.insert(0, repository_profile_candidate(repo_summary, repo_resource))
        memory_candidates_by_path["__repository__"] = [memory_candidates[0]]
        for item in chunks[1:]:
            edges.append(
                ResourceEdge(
                    repo_resource,
                    "CONTAINS",
                    str(item["resource_id"]),
                    "DECLARED",
                ).to_dict()
            )

        snapshot_id = str(uuid4())
        generated_at = datetime.now(timezone.utc).isoformat()
        snapshot = {
            "schema_version": "1.0",
            "snapshot_id": snapshot_id,
            "scanner_version": __version__,
            "generated_at": generated_at,
            "repository": repo_summary,
            "chunks": chunks,
            "edges": edges,
            "memory_candidates": memory_candidates,
            "deleted_paths": deleted_paths,
            "deleted_resources": deleted_resources,
            "deleted_memory_keys": deleted_memory_keys,
            "source_references": {
                "jira_keys": sorted(ticket_keys),
                "jira_projects": self.config.jira_projects,
                "confluence_page_ids": sorted(confluence_page_ids),
                "confluence_space_keys": self.config.confluence_space_keys,
                "servicenow_incident_ids": sorted(servicenow_incident_ids),
            },
            "scan_statistics": {
                "eligible_files": len(paths),
                "changed_files": len({item["path"] for item in chunks if item.get("path")}),
                "chunks": len(chunks),
                "edges": len(edges),
                "memory_candidates": len(memory_candidates),
                "deleted_paths": len(deleted_paths),
                "deleted_memory_keys": len(deleted_memory_keys),
                "skipped": len(skipped),
                "bytes_considered": total_bytes,
                "redactions": dict(redaction_counts),
            },
            "skipped": skipped[:1000],
        }
        self.pending_state = {
            "schema_version": 1,
            "repository_id": self.config.repository_id,
            "last_snapshot_id": snapshot_id,
            "last_commit": git["commit"],
            "scanned_at": generated_at,
            "files": current_files,
            "resources_by_path": resources_by_path,
            "memory_candidates_by_path": memory_candidates_by_path,
        }
        return snapshot



def _link_repository_graph(chunks: list[dict], edges: list[dict]) -> list[dict]:
    """Resolve cross-file calls/imports after all changed resources are available.

    Exact syntax is already extracted per file. This pass only resolves names to repository
    nodes, so every non-trivial link is labelled INFERRED or AMBIGUOUS rather than being
    presented as ground truth.
    """
    symbol_index: dict[str, list[str]] = {}
    path_to_file: dict[str, str] = {}
    for chunk in chunks:
        resource_id = str(chunk.get("resource_id", ""))
        path = str(chunk.get("path", ""))
        kind = str(chunk.get("kind", ""))
        if kind == "file" and path:
            path_to_file[path] = resource_id
        if kind not in {"function", "class", "symbol", "method", "interface", "type", "struct", "trait", "record", "enum", "constructor", "implementation", "declaration"}:
            continue
        for symbol in chunk.get("symbols", []):
            value = str(symbol).strip()
            if value:
                symbol_index.setdefault(value, []).append(resource_id)

    existing = {
        (str(edge.get("from_resource_id", "")), str(edge.get("relation", "")), str(edge.get("to_resource_id", "")))
        for edge in edges
    }
    output = list(edges)
    for chunk in chunks:
        source = str(chunk.get("resource_id", ""))
        path = str(chunk.get("path", ""))
        line = int(chunk.get("start_line", 1) or 1)
        for tag in chunk.get("tags", []):
            tag = str(tag)
            if tag.startswith("calls:"):
                symbol = tag.split(":", 1)[1]
                targets = [value for value in symbol_index.get(symbol, []) if value != source]
                if len(targets) == 1:
                    edge = ResourceEdge(
                        source, "CALLS", targets[0], provenance="INFERRED", confidence=0.85,
                        source_resource_id=source, source_path=path, source_line=line,
                        rationale=f"Unique repository symbol resolution for call {symbol}",
                    ).to_dict()
                    key = (source, "CALLS", targets[0])
                    if key not in existing:
                        output.append(edge); existing.add(key)
                elif 1 < len(targets) <= 5:
                    for target in targets:
                        key = (source, "CALLS", target)
                        if key in existing:
                            continue
                        output.append(ResourceEdge(
                            source, "CALLS", target, provenance="AMBIGUOUS", confidence=0.35,
                            source_resource_id=source, source_path=path, source_line=line,
                            rationale=f"Multiple repository symbols match call {symbol}",
                        ).to_dict())
                        existing.add(key)
            elif tag.startswith("imports:"):
                module = tag.split(":", 1)[1].replace(".", "/")
                candidates = [
                    f"{module}.py", f"{module}/__init__.py",
                    f"{module}.js", f"{module}.ts", f"{module}/index.js", f"{module}/index.ts",
                ]
                target = next((path_to_file[item] for item in candidates if item in path_to_file), None)
                if target and target != source:
                    key = (source, "IMPORTS", target)
                    if key not in existing:
                        output.append(ResourceEdge(
                            source, "IMPORTS", target, provenance="INFERRED", confidence=0.9,
                            source_resource_id=source, source_path=path, source_line=line,
                            rationale=f"Repository path resolution for import {module}",
                        ).to_dict())
                        existing.add(key)
    return output

def _extract_jira_url_keys(text: str) -> set[str]:
    import re

    return set(
        match.group(1)
        for match in re.finditer(
            r"(?:/browse/|[?&]selectedIssue=)([A-Z][A-Z0-9]{1,15}-\d+)",
            text,
            re.I,
        )
    )


def _extract_confluence_ids(text: str) -> set[str]:
    patterns = [
        re_compile(r"/pages/(\d+)(?:/|\b)"),
        re_compile(r"[?&]pageId=(\d+)"),
    ]
    output: set[str] = set()
    for pattern in patterns:
        output.update(pattern.findall(text))
    return output


def re_compile(pattern: str):
    import re

    return re.compile(pattern, re.I)


def _extract_servicenow_incidents(text: str, prefixes: list[str]) -> set[str]:
    import re

    configured = {value.upper() for value in prefixes if value}
    output = set(
        match.group(1).upper()
        for match in re.finditer(
            r"(?:number=|sysparm_query=number%3D|sysparm_query=number=)([A-Z]{2,10}\d{5,})",
            text,
            re.I,
        )
    )
    if configured:
        pattern = r"\b(" + "|".join(re.escape(value) for value in sorted(configured)) + r")\d{5,}\b"
        output.update(match.group(0).upper() for match in re.finditer(pattern, text, re.I))
    return output
