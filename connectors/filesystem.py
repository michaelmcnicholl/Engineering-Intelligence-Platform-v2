from __future__ import annotations

import json
from pathlib import Path


class FilesystemExportConnector:
    """Fallback for approved Jira/Confluence exports when live APIs are unavailable.

    The secure export process is external to this adapter. The adapter only reads files
    from an allow-listed local mount and rejects path traversal.
    """

    def __init__(self, root: str):
        self.root = Path(root).expanduser().resolve()

    def _resolve(self, source: str, resource_id: str) -> Path:
        safe_id = "".join(char for char in resource_id if char.isalnum() or char in "-_.")
        path = (self.root / source / f"{safe_id}.json").resolve()
        if self.root not in path.parents:
            raise ValueError("Export path is outside the approved root")
        return path

    def read(self, source: str, resource_id: str) -> dict:
        path = self._resolve(source, resource_id)
        return json.loads(path.read_text(encoding="utf-8"))
