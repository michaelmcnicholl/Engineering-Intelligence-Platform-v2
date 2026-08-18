from __future__ import annotations

import posixpath
import re
from datetime import date
from pathlib import PurePosixPath
from typing import Any

import yaml

from engineering_intelligence.okf.models import (
    OKFActorEvent,
    OKFAttester,
    OKFBundlePayload,
    OKFConcept,
    OKFConceptSummary,
    OKFExecutor,
    OKFParameter,
    OKFSource,
    OKFValidationIssue,
    OKFValidationReport,
)

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)(.*)\Z", re.DOTALL)
_LINK = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
_DATE_HEADING = re.compile(r"^## \d{4}-\d{2}-\d{2}\s*$", re.MULTILINE)
_RESERVED = {"index.md", "log.md"}
_STANDARD_KEYS = {
    "type", "title", "description", "resource", "tags", "sources", "usage_window",
    "generated", "verified", "status", "stale_after", "runtime", "parameters",
    "computation", "executor", "attester", "timestamp",
}


def _safe_path(path: str) -> str:
    normal = str(PurePosixPath(path.replace("\\", "/")))
    if normal.startswith("/") or normal == ".." or normal.startswith("../"):
        raise ValueError(f"Unsafe bundle path: {path}")
    return normal


def _frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER.match(text)
    if not match:
        raise ValueError("Missing YAML frontmatter")
    metadata = yaml.safe_load(match.group(1)) or {}
    if not isinstance(metadata, dict):
        raise ValueError("YAML frontmatter must be a mapping")
    return metadata, match.group(2).lstrip("\n")


def _verified(value: Any) -> list[OKFActorEvent]:
    if value is None:
        return []
    values = value if isinstance(value, list) else [value]
    return [OKFActorEvent.model_validate(item) for item in values]


def _links(path: str, body: str) -> list[str]:
    output: list[str] = []
    parent = posixpath.dirname(path)
    for raw in _LINK.findall(body):
        target = raw.split("#", 1)[0].strip()
        if not target or "://" in target or target.startswith("mailto:"):
            continue
        if target.startswith("/"):
            resolved = posixpath.normpath(target.lstrip("/"))
        else:
            resolved = posixpath.normpath(posixpath.join(parent, target))
        if resolved.endswith(".md"):
            output.append(resolved)
    return output


def parse_concept(path: str, text: str) -> OKFConcept:
    path = _safe_path(path)
    metadata, body = _frontmatter(text)
    concept_type = str(metadata.get("type", "")).strip()
    if not concept_type:
        raise ValueError("Frontmatter requires non-empty type")
    generated = metadata.get("generated")
    if generated is None and metadata.get("timestamp"):
        generated = {"by": "process:okf-v0.1-import", "at": metadata["timestamp"]}
    sources = [OKFSource.model_validate(item) for item in metadata.get("sources", []) or []]
    verified = _verified(metadata.get("verified"))
    title = str(metadata.get("title") or PurePosixPath(path).stem.replace("-", " ").title())
    extensions = {key: value for key, value in metadata.items() if key not in _STANDARD_KEYS}
    return OKFConcept(
        concept_id=path[:-3] if path.endswith(".md") else path,
        path=path,
        type=concept_type,
        title=title,
        description=str(metadata.get("description") or ""),
        resource=metadata.get("resource"),
        tags=set(metadata.get("tags") or []),
        sources=sources,
        usage_window=metadata.get("usage_window"),
        generated=OKFActorEvent.model_validate(generated) if generated else None,
        verified=verified,
        status=metadata.get("status", "stable"),
        stale_after=metadata.get("stale_after"),
        body=body,
        links=_links(path, body),
        extensions=extensions,
        runtime=metadata.get("runtime"),
        parameters=[OKFParameter.model_validate(item) for item in metadata.get("parameters", []) or []],
        computation=metadata.get("computation"),
        executor=OKFExecutor.model_validate(metadata["executor"]) if metadata.get("executor") else None,
        attester=OKFAttester.model_validate(metadata["attester"]) if metadata.get("attester") else None,
    )


def validate_bundle(bundle: OKFBundlePayload, today: date | None = None) -> tuple[OKFValidationReport, list[OKFConcept]]:
    today = today or date.today()
    issues: list[OKFValidationIssue] = []
    concepts: list[OKFConcept] = []
    normal_files: dict[str, str] = {}
    for raw_path, text in bundle.files.items():
        try:
            path = _safe_path(raw_path)
        except ValueError as exc:
            issues.append(OKFValidationIssue(severity="error", path=raw_path, message=str(exc)))
            continue
        normal_files[path] = text

    for path, text in sorted(normal_files.items()):
        name = PurePosixPath(path).name
        if not path.endswith(".md"):
            continue
        if name == "index.md":
            if path == "index.md" and text.startswith("---"):
                try:
                    metadata, _ = _frontmatter(text)
                    version = str(metadata.get("okf_version", "0.2"))
                    if version != "0.2":
                        issues.append(OKFValidationIssue(
                            severity="warning", path=path,
                            message=f"Bundle declares OKF {version}; consumer will use best-effort v0.2 parsing",
                        ))
                except ValueError as exc:
                    issues.append(OKFValidationIssue(severity="error", path=path, message=str(exc)))
            continue
        if name == "log.md":
            if text.strip() and not _DATE_HEADING.search(text):
                issues.append(OKFValidationIssue(
                    severity="warning", path=path,
                    message="log.md has no ISO YYYY-MM-DD date heading",
                ))
            continue
        try:
            concept = parse_concept(path, text)
            concepts.append(concept)
        except Exception as exc:
            issues.append(OKFValidationIssue(severity="error", path=path, message=str(exc)))
            continue
        if concept.type == "Attested Computation":
            if not concept.runtime:
                issues.append(OKFValidationIssue(severity="error", path=path, message="Attested Computation requires runtime"))
            if not concept.executor:
                issues.append(OKFValidationIssue(severity="warning", path=path, message="Attested Computation has no executor"))
            if not concept.attester:
                issues.append(OKFValidationIssue(severity="warning", path=path, message="Attested Computation has no attester"))
        for source in concept.sources:
            if not source.resource.strip():
                issues.append(OKFValidationIssue(severity="error", path=path, message="sources[].resource is required"))
        for target in concept.links:
            if target not in normal_files:
                issues.append(OKFValidationIssue(
                    severity="warning", path=path,
                    message=f"Broken or not-yet-written concept link: {target}",
                ))

    summaries = [
        OKFConceptSummary(
            concept_id=item.concept_id,
            type=item.type,
            title=item.title,
            trust_tier=item.trust_tier,
            status=item.status,
            stale=item.is_stale(today),
            source_count=len(item.sources),
            link_count=len(item.links),
            attested_computation=item.type == "Attested Computation",
        )
        for item in concepts
    ]
    return (
        OKFValidationReport(
            conformant=not any(item.severity == "error" for item in issues),
            concept_count=len(concepts),
            issues=issues,
            concepts=summaries,
        ),
        concepts,
    )
