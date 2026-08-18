from __future__ import annotations

import argparse
import json

from engineering_intelligence.config import get_settings
from engineering_intelligence.dependencies import get_store
from engineering_intelligence.ingestion.enrichment import SourceEnrichmentWorker


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    settings = get_settings()
    if not settings.jira_base_url and not settings.confluence_base_url:
        raise SystemExit("JIRA_BASE_URL or CONFLUENCE_BASE_URL must be configured")
    result = SourceEnrichmentWorker(get_store(), settings).run_once(args.limit)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
