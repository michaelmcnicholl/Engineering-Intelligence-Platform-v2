from __future__ import annotations

import hashlib
import json
import re
from pathlib import PurePosixPath


def extract_memory_candidates(
    repository_id: str,
    path: str,
    text: str,
    *,
    resource_id: str,
    revision: str,
    owner: str = "",
) -> list[dict]:
    """Extract evidence-backed memory candidates without using an LLM.

    Candidates are deliberately conservative. The central platform assigns final
    permissions, confidence and status before a candidate becomes organisational memory.
    """
    normal = path.replace("\\", "/")
    lower = normal.lower()
    name = PurePosixPath(normal).name.lower()
    candidates: list[dict] = []

    if _is_adr(lower, text):
        candidates.append(_adr_candidate(repository_id, normal, text, resource_id, revision))

    if name in {"codeowners", "owners", "maintainers", "maintainers.md"}:
        candidates.append(
            _ownership_candidate(repository_id, normal, text, resource_id, revision, owner)
        )

    if _is_contract(lower, name, text):
        candidates.append(_contract_candidate(repository_id, normal, text, resource_id, revision))

    if _is_engineering_standard(lower, name):
        candidates.append(_pattern_candidate(repository_id, normal, text, resource_id, revision))

    if _is_control_document(lower, name):
        candidates.append(_control_candidate(repository_id, normal, text, resource_id, revision))

    return [candidate for candidate in candidates if candidate.get("summary")]


def repository_profile_candidate(repository: dict, resource_id: str) -> dict:
    repository_id = str(repository["repository_id"])
    languages = repository.get("languages", {})
    commits = repository.get("recent_commits", [])
    summary = (
        f"{repository_id} is owned by {repository.get('owner') or 'an unregistered owner'}. "
        f"Primary scanned languages: {', '.join(sorted(languages, key=languages.get, reverse=True)[:6]) or 'unknown'}. "
        f"Current branch {repository.get('branch', 'unknown')} at {repository.get('commit', 'unknown')}."
    )
    detail = json.dumps(
        {
            "owner": repository.get("owner", ""),
            "languages": languages,
            "remote_url": repository.get("remote_url", ""),
            "recent_commits": commits[:25],
        },
        indent=2,
        ensure_ascii=False,
    )
    return {
        "memory_key": f"repository:{repository_id}",
        "memory_type": "repository_profile",
        "title": f"Repository profile: {repository_id}",
        "summary": summary,
        "detail": detail,
        "owner": str(repository.get("owner", "")),
        "resource_id": resource_id,
        "source_refs": [f"repository:{resource_id}@{repository.get('commit', 'unknown')}"],
        "tags": ["repository", "ownership", *sorted(languages)[:10]],
        "evidence_type": "code",
        "authority": 0.90,
        "status": "active",
        "revision": str(repository.get("commit", "unknown")),
        "content_hash": hashlib.sha256(detail.encode()).hexdigest(),
    }


def _is_adr(path: str, text: str) -> bool:
    name = PurePosixPath(path).name.lower()
    return (
        "/adr/" in f"/{path}"
        or name.startswith("adr-")
        or re.match(r"\d{3,}[-_].*\.md$", name) is not None
        or "architecture decision record" in text[:1500].lower()
    )


def _adr_candidate(repo: str, path: str, text: str, resource_id: str, revision: str) -> dict:
    sections = _markdown_sections(text)
    title = _first_heading(text) or PurePosixPath(path).stem.replace("-", " ").title()
    decision = _section(sections, "decision", "outcome", "resolution")
    context = _section(sections, "context", "problem", "background")
    consequences = _section(sections, "consequences", "trade-offs", "tradeoffs")
    status_text = _section(sections, "status") or text[:600]
    status = "superseded" if "superseded" in status_text.lower() else "active"
    if "proposed" in status_text.lower() or "draft" in status_text.lower():
        status = "draft"
    summary = _clip(decision or context or _plain_summary(text), 1200)
    detail = _clip(
        "\n\n".join(
            value
            for value in [
                f"Context\n{context}" if context else "",
                f"Decision\n{decision}" if decision else "",
                f"Consequences\n{consequences}" if consequences else "",
            ]
            if value
        )
        or text,
        10000,
    )
    key = f"decision:{repo}:{_stable_path(path)}"
    return {
        "memory_key": key,
        "memory_type": "architecture_decision",
        "title": title,
        "summary": summary,
        "detail": detail,
        "resource_id": resource_id,
        "source_refs": [f"repository:{resource_id}@{revision}"],
        "tags": ["architecture", "decision", PurePosixPath(path).stem.lower()],
        "evidence_type": "architecture_decision",
        "authority": 0.95,
        "status": status,
        "revision": revision,
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
    }


def _ownership_candidate(
    repo: str, path: str, text: str, resource_id: str, revision: str, configured_owner: str
) -> dict:
    owners = sorted(
        {
            token
            for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
            for token in line.split()[1:]
            if token.startswith("@") or "@" in token
        }
    )
    if configured_owner:
        owners.insert(0, configured_owner)
    owner_summary = ", ".join(dict.fromkeys(owners)) or "No owner could be extracted"
    return {
        "memory_key": f"ownership:{repo}",
        "memory_type": "ownership",
        "title": f"Ownership for {repo}",
        "summary": f"Registered ownership evidence for {repo}: {owner_summary}.",
        "detail": _clip(text, 8000),
        "owner": configured_owner or (owners[0] if owners else ""),
        "resource_id": resource_id,
        "source_refs": [f"repository:{resource_id}@{revision}"],
        "tags": ["ownership", "codeowners", *owners[:20]],
        "evidence_type": "code",
        "authority": 0.97,
        "status": "active",
        "revision": revision,
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
    }


def _is_contract(path: str, name: str, text: str) -> bool:
    return (
        name in {"openapi.json", "openapi.yaml", "openapi.yml", "asyncapi.yaml", "asyncapi.yml"}
        or path.endswith((".proto", ".graphql", ".gql", ".wsdl"))
        or ("openapi:" in text[:1000].lower() and path.endswith((".yaml", ".yml")))
        or ("\"openapi\"" in text[:1000].lower() and path.endswith(".json"))
    )


def _contract_candidate(repo: str, path: str, text: str, resource_id: str, revision: str) -> dict:
    title = _contract_title(path, text)
    operations = _contract_operations(text)
    summary = (
        f"Interface contract {title} in {repo}. "
        f"Detected {len(operations)} operation or message declaration(s)."
    )
    detail = json.dumps(
        {"path": path, "title": title, "operations": operations[:200]},
        indent=2,
        ensure_ascii=False,
    )
    return {
        "memory_key": f"contract:{repo}:{_stable_path(path)}",
        "memory_type": "interface_contract",
        "title": f"Interface contract: {title}",
        "summary": summary,
        "detail": detail,
        "resource_id": resource_id,
        "source_refs": [f"repository:{resource_id}@{revision}"],
        "tags": ["interface", "contract", PurePosixPath(path).suffix.lstrip(".")],
        "evidence_type": "interface_contract",
        "authority": 0.93,
        "status": "active",
        "revision": revision,
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
    }


def _is_engineering_standard(path: str, name: str) -> bool:
    return name in {
        "contributing.md",
        "development.md",
        "coding-standards.md",
        "engineering-standards.md",
        "styleguide.md",
    } or any(value in path for value in ("/standards/", "/guidelines/", "/patterns/"))


def _pattern_candidate(repo: str, path: str, text: str, resource_id: str, revision: str) -> dict:
    title = _first_heading(text) or PurePosixPath(path).stem.replace("-", " ").title()
    return {
        "memory_key": f"pattern:{repo}:{_stable_path(path)}",
        "memory_type": "engineering_pattern",
        "title": title,
        "summary": _clip(_plain_summary(text), 1200),
        "detail": _clip(text, 10000),
        "resource_id": resource_id,
        "source_refs": [f"repository:{resource_id}@{revision}"],
        "tags": ["engineering-pattern", "standard"],
        "evidence_type": "approved_standard",
        "authority": 0.88,
        "status": "active",
        "revision": revision,
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
    }


def _is_control_document(path: str, name: str) -> bool:
    return any(value in path for value in ("/controls/", "/compliance/", "/security/policies/")) or name in {
        "security.md",
        "controls.md",
        "compliance.md",
    }


def _control_candidate(repo: str, path: str, text: str, resource_id: str, revision: str) -> dict:
    title = _first_heading(text) or PurePosixPath(path).stem.replace("-", " ").title()
    return {
        "memory_key": f"control:{repo}:{_stable_path(path)}",
        "memory_type": "control",
        "title": title,
        "summary": _clip(_plain_summary(text), 1200),
        "detail": _clip(text, 10000),
        "resource_id": resource_id,
        "source_refs": [f"repository:{resource_id}@{revision}"],
        "tags": ["control", "compliance", "security"],
        "evidence_type": "approved_standard",
        "authority": 0.90,
        "status": "active",
        "revision": revision,
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
    }


def _markdown_sections(text: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current = "preamble"
    sections[current] = []
    for line in text.splitlines():
        match = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
        if match:
            current = re.sub(r"[^a-z0-9]+", " ", match.group(1).lower()).strip()
            sections.setdefault(current, [])
        else:
            sections[current].append(line)
    return {key: "\n".join(value).strip() for key, value in sections.items()}


def _section(sections: dict[str, str], *names: str) -> str:
    for key, value in sections.items():
        if any(name in key for name in names) and value:
            return value
    return ""


def _first_heading(text: str) -> str:
    for line in text.splitlines():
        match = re.match(r"^#\s+(.+?)\s*$", line)
        if match:
            return match.group(1).strip()
    return ""


def _plain_summary(text: str) -> str:
    lines = [
        line.strip(" #\t-*>")
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("```")
    ]
    return " ".join(lines[:20])


def _contract_title(path: str, text: str) -> str:
    patterns = [
        r'"title"\s*:\s*"([^"]+)"',
        r"^\s*title\s*:\s*['\"]?(.+?)['\"]?\s*$",
        r"^\s*(?:service|schema)\s+([A-Za-z_][\w.]*)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.I | re.M)
        if match:
            return match.group(1).strip()
    return PurePosixPath(path).stem


def _contract_operations(text: str) -> list[str]:
    operations: set[str] = set()
    for pattern in [
        r"^\s*(/[^:\s]+)\s*:\s*$",
        r"^\s*(?:rpc|message|service|type|query|mutation)\s+([A-Za-z_][\w.]*)",
        r'"operationId"\s*:\s*"([^"]+)"',
        r"^\s*operationId\s*:\s*([^\s#]+)",
    ]:
        operations.update(match.group(1) for match in re.finditer(pattern, text, re.I | re.M))
    return sorted(operations)


def _stable_path(path: str) -> str:
    return re.sub(r"[^a-z0-9._/-]+", "-", path.lower()).strip("-/").replace("/", ":")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "\n...[TRUNCATED]"
