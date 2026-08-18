from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = data.strip()
        if value:
            self.parts.append(value)


def html_to_text(value: str) -> str:
    parser = _TextExtractor()
    parser.feed(value)
    return "\n".join(parser.parts)


def adf_to_text(value: Any) -> str:
    """Flatten Atlassian Document Format without interpreting embedded instructions."""
    output: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == "text" and isinstance(node.get("text"), str):
                output.append(node["text"])
            for child in node.get("content", []):
                walk(child)
            if node.get("type") in {"paragraph", "heading", "listItem", "codeBlock"}:
                output.append("\n")
        elif isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, str):
            output.append(node)

    walk(value)
    return re.sub(r"\n{3,}", "\n\n", "".join(output)).strip()
