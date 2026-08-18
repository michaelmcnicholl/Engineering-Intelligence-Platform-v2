from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path


def serialise(snapshot: dict) -> bytes:
    raw = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return gzip.compress(raw, compresslevel=6, mtime=0)


def deserialise(payload: bytes) -> dict:
    return json.loads(gzip.decompress(payload).decode("utf-8"))


def partition_snapshot(
    snapshot: dict,
    *,
    max_raw_bytes: int = 10_000_000,
    max_chunks: int = 5_000,
) -> list[dict]:
    """Partition large repositories into ordered, independently retryable segments."""
    chunks = list(snapshot.get("chunks", []))
    if not chunks:
        chunks = []
    repository_chunk = next((item for item in chunks if item.get("kind") == "repository"), None)
    content_chunks = [item for item in chunks if item is not repository_chunk]
    groups: list[list[dict]] = []
    current: list[dict] = []
    current_bytes = 0
    for chunk in content_chunks:
        size = len(json.dumps(chunk, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        if current and (len(current) >= max_chunks or current_bytes + size > max_raw_bytes):
            groups.append(current)
            current = []
            current_bytes = 0
        current.append(chunk)
        current_bytes += size
    if current or not groups:
        groups.append(current)

    base = {
        key: value
        for key, value in snapshot.items()
        if key not in {
            "chunks", "edges", "memory_candidates", "deleted_paths",
            "deleted_resources", "deleted_memory_keys"
        }
    }
    all_edges = list(snapshot.get("edges", []))
    segments: list[dict] = []
    count = len(groups)
    for index, group in enumerate(groups):
        resources = {str(item.get("resource_id")) for item in group}
        segment_chunks = ([repository_chunk] if repository_chunk else []) + group
        segment_edges = [
            edge
            for edge in all_edges
            if str(edge.get("to_resource_id")) in resources
            or str(edge.get("from_resource_id")) in resources
        ]
        segment = {
            **base,
            "segment_index": index,
            "segment_count": count,
            "chunks": segment_chunks,
            "edges": segment_edges,
            "memory_candidates": snapshot.get("memory_candidates", []) if index == 0 else [],
            "deleted_paths": snapshot.get("deleted_paths", []) if index == count - 1 else [],
            "deleted_resources": snapshot.get("deleted_resources", []) if index == count - 1 else [],
            "deleted_memory_keys": snapshot.get("deleted_memory_keys", []) if index == count - 1 else [],
        }
        segments.append(segment)
    return segments


def write_bundle(snapshot: dict, output: str | Path) -> tuple[Path, str]:
    path = Path(output).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = serialise(snapshot)
    path.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    path.with_suffix(path.suffix + ".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    return path, digest


def write_bundles(segments: list[dict], output: str | Path) -> list[tuple[Path, str]]:
    base = Path(output).expanduser().resolve()
    if len(segments) == 1:
        return [write_bundle(segments[0], base)]
    suffix = "".join(base.suffixes) or ".context.json.gz"
    stem = base.name[: -len(suffix)] if suffix else base.name
    results: list[tuple[Path, str]] = []
    for segment in segments:
        index = int(segment["segment_index"]) + 1
        count = int(segment["segment_count"])
        path = base.with_name(f"{stem}.part-{index:04d}-of-{count:04d}{suffix}")
        results.append(write_bundle(segment, path))
    return results
