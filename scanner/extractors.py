from __future__ import annotations

import ast
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath


@dataclass(slots=True)
class Chunk:
    resource_id: str
    path: str
    title: str
    kind: str
    language: str
    content: str
    start_line: int
    end_line: int
    symbols: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    content_hash: str = ""
    redactions: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class ResourceEdge:
    from_resource_id: str
    relation: str
    to_resource_id: str
    provenance: str = "EXTRACTED"
    confidence: float = 1.0
    source_resource_id: str = ""
    source_path: str = ""
    source_line: int | None = None
    rationale: str = ""

    def __post_init__(self) -> None:
        legacy = {
            "DECLARED": ("EXTRACTED", 1.0),
            "STATIC": ("EXTRACTED", 1.0),
            "OBSERVED": ("EXTRACTED", 0.98),
            "CURATED": ("EXTRACTED", 1.0),
            "INFERRED": ("INFERRED", 0.8),
            "AMBIGUOUS": ("AMBIGUOUS", 0.45),
        }
        if self.provenance.upper() in legacy:
            self.provenance, default_score = legacy[self.provenance.upper()]
            if self.confidence == 1.0 and self.provenance != "EXTRACTED":
                self.confidence = default_score

    def to_dict(self) -> dict:
        payload = asdict(self)
        # Compatibility for pre-1.1 ingestion implementations.
        payload["legacy_confidence"] = {
            "EXTRACTED": "STATIC",
            "INFERRED": "INFERRED",
            "AMBIGUOUS": "AMBIGUOUS",
        }[self.provenance]
        return payload


_EXTENSION_LANGUAGE = {
    ".py": "python", ".pyi": "python", ".js": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".java": "java", ".kt": "kotlin",
    ".kts": "kotlin", ".go": "go", ".rs": "rust", ".cs": "csharp", ".cpp": "cpp",
    ".cc": "cpp", ".cxx": "cpp", ".c": "c", ".h": "c", ".hpp": "cpp",
    ".rb": "ruby", ".php": "php", ".scala": "scala", ".sql": "sql",
    ".md": "markdown", ".rst": "rst", ".json": "json", ".yaml": "yaml",
    ".yml": "yaml", ".toml": "toml", ".xml": "xml", ".gradle": "gradle",
    ".sh": "shell", ".bash": "shell", ".ps1": "powershell", ".tf": "terraform",
}
_RATIONALE_RE = re.compile(
    r"^\s*(?://+|#+|/\*+|\*+)\s*(WHY|NOTE|IMPORTANT|HACK|RATIONALE|DECISION)\s*:\s*(.+?)\s*(?:\*/)?$",
    re.I,
)


def language_for(path: str) -> str:
    pure = PurePosixPath(path)
    if pure.name in {"Dockerfile", "Jenkinsfile", "Makefile"}:
        return pure.name.lower()
    return _EXTENSION_LANGUAGE.get(pure.suffix.lower(), "text")


def _resource(repo_id: str, path: str, symbol: str | None = None) -> str:
    base = f"repo:{repo_id}:{path}"
    return f"{base}#{symbol}" if symbol else base


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _clip(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    head = max_chars * 3 // 4
    tail = max_chars - head
    return text[:head] + "\n...[TRUNCATED BY CONTEXT SCANNER]...\n" + text[-tail:]


def _line_chunks(repo_id: str, path: str, text: str, language: str, max_chars: int) -> list[Chunk]:
    lines = text.splitlines()
    if not lines:
        return []
    chunks: list[Chunk] = []
    start = 0
    index = 1
    while start < len(lines):
        current: list[str] = []
        chars = 0
        end = start
        while end < len(lines) and (chars + len(lines[end]) + 1 <= max_chars or not current):
            current.append(lines[end])
            chars += len(lines[end]) + 1
            end += 1
        body = "\n".join(current)
        chunks.append(
            Chunk(
                resource_id=_resource(repo_id, path, f"chunk-{index}"),
                path=path,
                title=f"{path} lines {start + 1}-{end}",
                kind="text_chunk",
                language=language,
                content=body,
                start_line=start + 1,
                end_line=end,
                content_hash=_hash(body),
            )
        )
        index += 1
        start = max(end, start + 1)
    return chunks


def _rationale_chunks(
    repo_id: str,
    path: str,
    lines: list[str],
    targets: list[tuple[int, int, str]],
    language: str,
) -> tuple[list[Chunk], list[ResourceEdge]]:
    chunks: list[Chunk] = []
    edges: list[ResourceEdge] = []
    file_resource = _resource(repo_id, path)
    for index, line in enumerate(lines, start=1):
        match = _RATIONALE_RE.match(line)
        if not match:
            continue
        label, statement = match.groups()
        target = next(
            (resource for start, end, resource in targets if start <= index <= end),
            file_resource,
        )
        rationale_id = _resource(repo_id, path, f"rationale-{index}")
        content = f"{label.upper()}: {statement.strip()}"
        chunks.append(
            Chunk(
                resource_id=rationale_id,
                path=path,
                title=f"{path} rationale at line {index}",
                kind="rationale",
                language=language,
                content=content,
                start_line=index,
                end_line=index,
                tags=["rationale", label.lower()],
                content_hash=_hash(content),
            )
        )
        edges.append(
            ResourceEdge(
                rationale_id,
                "RATIONALE_FOR",
                target,
                provenance="EXTRACTED",
                confidence=1.0,
                source_resource_id=rationale_id,
                source_path=path,
                source_line=index,
                rationale="Explicit rationale comment",
            )
        )
    return chunks, edges


def _docstring_rationale(
    repo_id: str,
    path: str,
    language: str,
    target: str,
    name: str,
    docstring: str,
    start_line: int,
) -> tuple[Chunk, ResourceEdge]:
    rationale_id = _resource(repo_id, path, f"rationale-{name}-docstring")
    chunk = Chunk(
        resource_id=rationale_id,
        path=path,
        title=f"{path}::{name} rationale",
        kind="rationale",
        language=language,
        content=docstring,
        start_line=start_line,
        end_line=start_line + max(0, docstring.count("\n")),
        tags=["rationale", "docstring"],
        content_hash=_hash(docstring),
    )
    edge = ResourceEdge(
        rationale_id,
        "RATIONALE_FOR",
        target,
        provenance="EXTRACTED",
        confidence=1.0,
        source_resource_id=rationale_id,
        source_path=path,
        source_line=start_line,
        rationale="Python docstring",
    )
    return chunk, edge


def _python_chunks(repo_id: str, path: str, text: str, max_chars: int) -> tuple[list[Chunk], list[ResourceEdge]]:
    lines = text.splitlines()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        chunks = _line_chunks(repo_id, path, text, "python", max_chars)
        rationale_chunks, rationale_edges = _rationale_chunks(repo_id, path, lines, [], "python")
        return chunks + rationale_chunks, rationale_edges

    chunks: list[Chunk] = []
    edges: list[ResourceEdge] = []
    file_resource = _resource(repo_id, path)
    imports: list[str] = []
    preamble_end = 0
    definitions = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    resources = {node.name: _resource(repo_id, path, node.name) for node in definitions}
    ranges = [
        (node.lineno, getattr(node, "end_lineno", node.lineno), resources[node.name])
        for node in definitions
    ]

    module_doc = ast.get_docstring(tree, clean=False)
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            preamble_end = max(preamble_end, getattr(node, "end_lineno", node.lineno))
            if isinstance(node, ast.Import):
                imports.extend(alias.name for alias in node.names)
            elif node.module:
                imports.append(node.module)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            preamble_end = max(preamble_end, getattr(node, "end_lineno", node.lineno))

    if preamble_end or module_doc:
        body = _clip("\n".join(lines[: max(1, preamble_end)]), max_chars)
        chunks.append(
            Chunk(
                resource_id=file_resource,
                path=path,
                title=f"{path} module context",
                kind="module",
                language="python",
                content=body,
                start_line=1,
                end_line=max(1, preamble_end),
                symbols=imports,
                tags=[f"imports:{name}" for name in imports[:50]],
                content_hash=_hash(body),
            )
        )
        if module_doc:
            chunk, edge = _docstring_rationale(
                repo_id, path, "python", file_resource, "module", module_doc, 1
            )
            chunks.append(chunk)
            edges.append(edge)

    for node in definitions:
        start = max(1, node.lineno)
        end = max(start, getattr(node, "end_lineno", node.lineno))
        body = _clip("\n".join(lines[start - 1:end]), max_chars)
        name = node.name
        kind = "class" if isinstance(node, ast.ClassDef) else "function"
        calls: set[str] = set()
        resource_id = resources[name]
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                call_name = ""
                if isinstance(child.func, ast.Name):
                    call_name = child.func.id
                elif isinstance(child.func, ast.Attribute):
                    call_name = child.func.attr
                if call_name:
                    calls.add(call_name)
                    target = resources.get(call_name)
                    if target and target != resource_id:
                        edges.append(
                            ResourceEdge(
                                resource_id,
                                "CALLS",
                                target,
                                provenance="EXTRACTED",
                                confidence=1.0,
                                source_resource_id=resource_id,
                                source_path=path,
                                source_line=getattr(child, "lineno", start),
                                rationale="AST-resolved local call",
                            )
                        )
        if isinstance(node, ast.ClassDef):
            for base in node.bases:
                base_name = base.id if isinstance(base, ast.Name) else ""
                target = resources.get(base_name)
                if target:
                    edges.append(
                        ResourceEdge(
                            resource_id,
                            "EXTENDS",
                            target,
                            provenance="EXTRACTED",
                            confidence=1.0,
                            source_resource_id=resource_id,
                            source_path=path,
                            source_line=start,
                            rationale="AST-resolved inheritance",
                        )
                    )
        chunks.append(
            Chunk(
                resource_id=resource_id,
                path=path,
                title=f"{path}::{name}",
                kind=kind,
                language="python",
                content=body,
                start_line=start,
                end_line=end,
                symbols=[name],
                tags=[f"calls:{value}" for value in sorted(calls)[:100]],
                content_hash=_hash(body),
            )
        )
        edges.append(
            ResourceEdge(
                file_resource,
                "DEFINES",
                resource_id,
                source_resource_id=file_resource,
                source_path=path,
                source_line=start,
                rationale="AST definition",
            )
        )
        docstring = ast.get_docstring(node, clean=False)
        if docstring:
            chunk, edge = _docstring_rationale(
                repo_id, path, "python", resource_id, name, docstring, start
            )
            chunks.append(chunk)
            edges.append(edge)

    rationale_chunks, rationale_edges = _rationale_chunks(repo_id, path, lines, ranges, "python")
    chunks.extend(rationale_chunks)
    edges.extend(rationale_edges)
    if not chunks:
        chunks = _line_chunks(repo_id, path, text, "python", max_chars)
    return chunks, edges


_FUNCTION_PATTERNS = {
    "javascript": re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function\s+([A-Za-z_$][\w$]*)|class\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"),
    "typescript": re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function\s+([A-Za-z_$][\w$]*)|class\s+([A-Za-z_$][\w$]*)|interface\s+([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"),
    "java": re.compile(r"^\s*(?:(?:public|protected|private|static|final|abstract|synchronized|native)\s+)*(?:class|interface|enum|record)\s+([A-Za-z_$][\w$]*)|^\s*(?:(?:public|protected|private|static|final|abstract|synchronized|native)\s+)+[\w<>,.?\[\]]+\s+([A-Za-z_$][\w$]*)\s*\("),
    "kotlin": re.compile(r"^\s*(?:data\s+)?(?:class|interface|object)\s+([A-Za-z_][\w]*)|^\s*(?:suspend\s+)?fun\s+([A-Za-z_][\w]*)\s*\("),
    "go": re.compile(r"^\s*(?:func\s+(?:\([^)]*\)\s*)?([A-Za-z_][\w]*)|type\s+([A-Za-z_][\w]*)\s+(?:struct|interface))"),
    "csharp": re.compile(r"^\s*(?:(?:public|private|protected|internal|static|sealed|abstract|partial|async)\s+)*(?:class|interface|record|struct|enum)\s+([A-Za-z_][\w]*)|^\s*(?:(?:public|private|protected|internal|static|virtual|override|async)\s+)+[\w<>,.?\[\]]+\s+([A-Za-z_][\w]*)\s*\("),
    "rust": re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_][\w]*)|^\s*(?:pub\s+)?(?:struct|enum|trait)\s+([A-Za-z_][\w]*)"),
}
_CALL_RE = re.compile(r"\b([A-Za-z_$][\w$]*)\s*\(")


def _brace_chunks(repo_id: str, path: str, text: str, language: str, max_chars: int) -> tuple[list[Chunk], list[ResourceEdge]]:
    pattern = _FUNCTION_PATTERNS.get(language)
    if not pattern:
        chunks = _line_chunks(repo_id, path, text, language, max_chars)
        rationale_chunks, rationale_edges = _rationale_chunks(
            repo_id, path, text.splitlines(), [], language
        )
        return chunks + rationale_chunks, rationale_edges
    lines = text.splitlines()
    starts: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        match = pattern.search(line)
        if match:
            name = next((value for value in match.groups() if value), f"symbol-{index + 1}")
            starts.append((index, name))
    if not starts:
        chunks = _line_chunks(repo_id, path, text, language, max_chars)
        rationale_chunks, rationale_edges = _rationale_chunks(repo_id, path, lines, [], language)
        return chunks + rationale_chunks, rationale_edges
    chunks: list[Chunk] = []
    edges: list[ResourceEdge] = []
    file_resource = _resource(repo_id, path)
    resources = {name: _resource(repo_id, path, name) for _, name in starts}
    ranges: list[tuple[int, int, str]] = []
    for position, (start, name) in enumerate(starts):
        end = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        body = _clip("\n".join(lines[start:end]), max_chars)
        resource_id = resources[name]
        calls = sorted(set(_CALL_RE.findall(body)) - {name})
        chunks.append(
            Chunk(
                resource_id=resource_id,
                path=path,
                title=f"{path}::{name}",
                kind="symbol",
                language=language,
                content=body,
                start_line=start + 1,
                end_line=end,
                symbols=[name],
                tags=[f"calls:{value}" for value in calls[:100]],
                content_hash=_hash(body),
            )
        )
        ranges.append((start + 1, end, resource_id))
        edges.append(
            ResourceEdge(
                file_resource,
                "DEFINES",
                resource_id,
                source_resource_id=file_resource,
                source_path=path,
                source_line=start + 1,
                rationale="Deterministic declaration extraction",
            )
        )
        for call in calls:
            target = resources.get(call)
            if target and target != resource_id:
                edges.append(
                    ResourceEdge(
                        resource_id,
                        "CALLS",
                        target,
                        provenance="INFERRED",
                        confidence=0.72,
                        source_resource_id=resource_id,
                        source_path=path,
                        source_line=start + 1,
                        rationale="Regex-resolved local call; install Tree-sitter extra for AST certainty",
                    )
                )
    rationale_chunks, rationale_edges = _rationale_chunks(repo_id, path, lines, ranges, language)
    chunks.extend(rationale_chunks)
    edges.extend(rationale_edges)
    return chunks, edges


def _markdown_chunks(repo_id: str, path: str, text: str, max_chars: int) -> list[Chunk]:
    lines = text.splitlines()
    headings = [
        (index, line.lstrip("# ").strip())
        for index, line in enumerate(lines)
        if re.match(r"^#{1,6}\s+", line)
    ]
    if not headings:
        return _line_chunks(repo_id, path, text, "markdown", max_chars)
    chunks: list[Chunk] = []
    for position, (start, heading) in enumerate(headings):
        end = headings[position + 1][0] if position + 1 < len(headings) else len(lines)
        body = _clip("\n".join(lines[start:end]), max_chars)
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", heading).strip("-")[:80] or str(start + 1)
        chunks.append(
            Chunk(
                resource_id=_resource(repo_id, path, slug),
                path=path,
                title=f"{path}: {heading}",
                kind="document_section",
                language="markdown",
                content=body,
                start_line=start + 1,
                end_line=end,
                symbols=[heading],
                content_hash=_hash(body),
            )
        )
    return chunks


def _json_chunks(repo_id: str, path: str, text: str, max_chars: int) -> list[Chunk]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return _line_chunks(repo_id, path, text, "json", max_chars)
    if not isinstance(value, dict):
        return _line_chunks(repo_id, path, text, "json", max_chars)
    chunks: list[Chunk] = []
    for key, item in value.items():
        body = _clip(json.dumps({key: item}, indent=2, ensure_ascii=False), max_chars)
        chunks.append(
            Chunk(
                resource_id=_resource(repo_id, path, str(key)),
                path=path,
                title=f"{path}: {key}",
                kind="structured_section",
                language="json",
                content=body,
                start_line=1,
                end_line=text.count("\n") + 1,
                symbols=[str(key)],
                content_hash=_hash(body),
            )
        )
    return chunks


def extract(repo_id: str, path: str, text: str, max_chars: int) -> tuple[list[Chunk], list[ResourceEdge]]:
    language = language_for(path)
    if language == "python":
        return _python_chunks(repo_id, path, text, max_chars)
    if language in _FUNCTION_PATTERNS:
        try:
            from engineering_intelligence.scanner.tree_sitter_adapter import extract_with_tree_sitter

            result = extract_with_tree_sitter(repo_id, path, text, language, max_chars)
            if result is not None:
                return result
        except (ImportError, RuntimeError, TypeError, ValueError):
            pass
        return _brace_chunks(repo_id, path, text, language, max_chars)
    if language == "markdown":
        return _markdown_chunks(repo_id, path, text, max_chars), []
    if language == "json":
        return _json_chunks(repo_id, path, text, max_chars), []
    chunks = _line_chunks(repo_id, path, text, language, max_chars)
    rationale_chunks, rationale_edges = _rationale_chunks(
        repo_id, path, text.splitlines(), [], language
    )
    return chunks + rationale_chunks, rationale_edges
