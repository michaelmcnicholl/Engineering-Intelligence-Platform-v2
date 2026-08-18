from __future__ import annotations

import hashlib
import shutil
import tempfile
import zipapp
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
TARGET = DIST / "engineering-intelligence-scanner.pyz"


def main() -> int:
    DIST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        staging = Path(directory)
        package = staging / "engineering_intelligence"
        package.mkdir()
        shutil.copy2(ROOT / "engineering_intelligence" / "__init__.py", package / "__init__.py")
        shutil.copytree(ROOT / "engineering_intelligence" / "scanner", package / "scanner")
        zipapp.create_archive(
            staging,
            target=TARGET,
            interpreter="/usr/bin/env python3",
            main="engineering_intelligence.scanner.cli:main",
            compressed=True,
        )
    digest = hashlib.sha256(TARGET.read_bytes()).hexdigest()
    (DIST / f"{TARGET.name}.sha256").write_text(
        f"{digest}  dist/{TARGET.name}\n", encoding="utf-8"
    )
    TARGET.chmod(0o755)
    print(TARGET)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
