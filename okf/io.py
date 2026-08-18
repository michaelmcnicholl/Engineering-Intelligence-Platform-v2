from __future__ import annotations

from pathlib import Path

from engineering_intelligence.okf.models import OKFBundlePayload


def load_bundle_directory(path: str | Path) -> OKFBundlePayload:
    root = Path(path).resolve()
    if not root.is_dir():
        raise ValueError(f"OKF bundle directory does not exist: {root}")
    files: dict[str, str] = {}
    for item in sorted(root.rglob("*")):
        if not item.is_file():
            continue
        relative = item.relative_to(root).as_posix()
        if item.suffix.lower() in {".md", ".py", ".sql", ".yaml", ".yml", ".json", ".txt"}:
            files[relative] = item.read_text(encoding="utf-8")
    return OKFBundlePayload(files=files)


def write_bundle_directory(bundle: OKFBundlePayload, path: str | Path) -> Path:
    root = Path(path).resolve()
    root.mkdir(parents=True, exist_ok=True)
    for relative, content in bundle.files.items():
        target = (root / relative).resolve()
        if root not in target.parents and target != root:
            raise ValueError(f"Unsafe OKF output path: {relative}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root
