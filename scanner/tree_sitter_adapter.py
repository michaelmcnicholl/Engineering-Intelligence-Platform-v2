from __future__ import annotations

import importlib
import re
from collections.abc import Iterator
from typing import Any

from engineering_intelligence.scanner.extractors import Chunk, ResourceEdge

_LANGUAGE_MODULES: dict[str, tuple[str, str]] = {
    "javascript": ("tree_sitter_javascript", "language"),
    "typescript": ("tree_sitter_typescript", "language_typescript"),
    "java": ("tree_sitter_java", "language"),
    "go": ("tree_sitter_go", "language"),
    "rust": ("tree_sitter_rust", "language"),
    "csharp": ("tree_sitter_c_sharp", "language"),
}
_DEFINITION_TYPES: dict[str, dict[str, str]] = {
    "javascript": {
        "function_declaration": "function",
        "class_declaration": "class",
        "method_definition": "method",
        "lexical_declaration": "declaration",
    },
    "typescript": {
        "function_declaration": "function",
        "class_declaration": "class",
        "interface_declaration": "interface",
        "method_definition": "method",
        "type_alias_declaration": "type",
        "enum_declaration": "enum",
        "lexical_declaration": "declaration",
    },
    "java": {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "enum_declaration": "enum",
        "record_declaration": "record",
        "method_declaration": "method",
        "constructor_declaration": "constructor",
    },
    "go": {
        "function_declaration": "function",
        "method_declaration": "method",
        "type_declaration": "type",
    },
    "rust": {
        "function_item": "function",
        "struct_item": "struct",
        "enum_item": "enum",
        "trait_item": "trait",
        "impl_item": "implementation",
    },
    "csharp": {
        "class_declaration": "class",
        "interface_declaration": "interface",
        "record_declaration": "record",
        "struct_declaration": "struct",
        "enum_declaration": "enum",
        "method_declaration": "method",
        "constructor_declaration": "constructor",
    },
}
_CALL_TYPES = {"call_expression", "invocation_expression"}
_RATIONALE_RE = re.compile(
    r"(?is)^(?:\s*//+|\s*/\*+|\s*\*+)\s*(WHY|NOTE|IMPORTANT|HACK|RATIONALE|DECISION)\s*:\s*(.+?)(?:\*/)?\s*$"
)
_IDENTIFIER_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


def _walk(node: Any) -> Iterator[Any]:
    yield node
    for child in node.children:
        yield from _walk(child)


def _text(source: bytes, node: Any) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _name(source: bytes, node: Any) -> str:
    for field in ("name", "declarator", "type"):
        child = node.child_by_field_name(field)
        if child is not None:
            matches = _IDENTIFIER_RE.findall(_text(source, child))
            if matches:
                return matches[-1]
    matches = _IDENTIFIER_RE.findall(_text(source, node).split("\n", 1)[0])
    return matches[-1] if matches else f"symbol-{node.start_point[0] + 1}"


def _call_name(source: bytes, node: Any) -> str:
    child = node.child_by_field_name("function") or node.child_by_field_name("name")
    material = _text(source, child or node)
    matches = _IDENTIFIER_RE.findall(material)
    return matches[-1] if matches else ""


def _load_parser(language: str):
    from tree_sitter import Language, Parser

    module_name, function_name = _LANGUAGE_MODULES[language]
    module = importlib.import_module(module_name)
    capsule = getattr(module, function_name)()
    try:
        grammar = Language(capsule)
    except TypeError:
        grammar = capsule
    try:
        return Parser(grammar)
    except TypeError:
        parser = Parser()
        parser.language = grammar
        return parser


def extract_with_tree_sitter(
    repo_id: str,
    path: str,
    text: str,
    language: str,
    max_chars: int,
) -> tuple[list[Chunk], list[ResourceEdge]] | None:
    if language not in _LANGUAGE_MODULES:
        return None
    parser = _load_parser(language)
    source = text.encode("utf-8")
    tree = parser.parse(source)
    root = tree.root_node
    if root.has_error and not root.children:
        return None

    definitions = [
        node for node in _walk(root)
        if node.type in _DEFINITION_TYPES[language]
    ]
    if not definitions:
        return None

    file_resource = f"repo:{repo_id}:{path}"
    resources: dict[str, str] = {}
    node_resources: dict[int, str] = {}
    chunks: list[Chunk] = []
    edges: list[ResourceEdge] = []
    for node in definitions:
        name = _name(source, node)
        # Nested methods can share a name, so line number makes the resource stable and unique.
        key = name if name not in resources else f"{name}@{node.start_point[0] + 1}"
        resource_id = f"{file_resource}#{key}"
        resources.setdefault(name, resource_id)
        node_resources[id(node)] = resource_id
        body = _text(source, node)
        if len(body) > max_chars:
            head = max_chars * 3 // 4
            body = body[:head] + "\n...[TRUNCATED BY CONTEXT SCANNER]...\n" + body[-(max_chars-head):]
        chunks.append(
            Chunk(
                resource_id=resource_id,
                path=path,
                title=f"{path}::{name}",
                kind=_DEFINITION_TYPES[language][node.type],
                language=language,
                content=body,
                start_line=node.start_point[0] + 1,
                end_line=node.end_point[0] + 1,
                symbols=[name],
                tags=["parser:tree-sitter"],
            )
        )
        edges.append(
            ResourceEdge(
                file_resource,
                "DEFINES",
                resource_id,
                source_resource_id=file_resource,
                source_path=path,
                source_line=node.start_point[0] + 1,
                rationale="Tree-sitter AST definition",
            )
        )

    # Connect resolved calls to definitions in the same file. Cross-file references are
    # resolved by the repository-level symbol linker after all files have been parsed.
    for definition in definitions:
        source_id = node_resources[id(definition)]
        calls: set[str] = set()
        for child in _walk(definition):
            if child.type not in _CALL_TYPES:
                continue
            called = _call_name(source, child)
            if not called:
                continue
            calls.add(called)
            target_id = resources.get(called)
            if target_id and target_id != source_id:
                edges.append(
                    ResourceEdge(
                        source_id,
                        "CALLS",
                        target_id,
                        source_resource_id=source_id,
                        source_path=path,
                        source_line=child.start_point[0] + 1,
                        rationale="Tree-sitter AST-resolved local call",
                    )
                )
        for chunk in chunks:
            if chunk.resource_id == source_id:
                chunk.tags.extend(f"calls:{name}" for name in sorted(calls)[:100])
                break

    # Lift explicit rationale comments into first-class graph nodes.
    for node in _walk(root):
        if "comment" not in node.type:
            continue
        raw = _text(source, node)
        match = _RATIONALE_RE.match(raw)
        if not match:
            continue
        label, statement = match.groups()
        line = node.start_point[0] + 1
        target = file_resource
        containing = [
            definition for definition in definitions
            if definition.start_byte <= node.start_byte <= definition.end_byte
        ]
        if containing:
            target = node_resources[id(min(containing, key=lambda item: item.end_byte - item.start_byte))]
        rationale_id = f"{file_resource}#rationale-{line}"
        content = f"{label.upper()}: {statement.strip()}"
        chunks.append(
            Chunk(
                resource_id=rationale_id,
                path=path,
                title=f"{path} rationale at line {line}",
                kind="rationale",
                language=language,
                content=content,
                start_line=line,
                end_line=node.end_point[0] + 1,
                tags=["rationale", label.lower(), "parser:tree-sitter"],
            )
        )
        edges.append(
            ResourceEdge(
                rationale_id,
                "RATIONALE_FOR",
                target,
                source_resource_id=rationale_id,
                source_path=path,
                source_line=line,
                rationale="Explicit rationale comment",
            )
        )
    return chunks, edges
