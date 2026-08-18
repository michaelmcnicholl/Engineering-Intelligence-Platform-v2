from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering_intelligence.config import get_settings
from engineering_intelligence.dependencies import get_store
from engineering_intelligence.domain.models import MemoryMaintenanceRequest, Principal
from engineering_intelligence.memory.maintenance import MemoryMaintenanceService


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the central organisational-memory consolidation cycle."
    )
    parser.add_argument(
        "--repository",
        action="append",
        default=[],
        help="Limit maintenance to a repository. Repeat for multiple repositories.",
    )
    parser.add_argument("--window-days", type=int, default=None)
    parser.add_argument("--stale-after-days", type=int, default=None)
    parser.add_argument("--quick-reference", type=int, default=None)
    parser.add_argument("--apply", action="store_true", help="Apply changes; default is dry-run")
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--run-if-due",
        action="store_true",
        help="Exit without running when no time or signal trigger is due.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = get_settings()
    request = MemoryMaintenanceRequest(
        repository_ids=set(args.repository),
        observation_window_days=(
            args.window_days or settings.memory_consolidation_window_days
        ),
        stale_after_days=args.stale_after_days or settings.memory_stale_after_days,
        max_quick_reference=(
            args.quick_reference or settings.memory_quick_reference_limit
        ),
        dry_run=not args.apply,
        force=args.force,
    )
    service = MemoryMaintenanceService(get_store(), settings)
    status = service.check_due(request)
    if args.run_if_due and not status.due:
        print(json.dumps(status.model_dump(mode="json"), indent=2, sort_keys=True))
        return 0
    principal = Principal(
        user_id="memory-maintenance-worker",
        scopes={"memory:read", "memory:write", "memory:admin"},
        model_class="local",
    )
    report = service.run(request, principal)
    print(json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
