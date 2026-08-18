"""Compatibility exports for local graph reporting.

Local reporting lives in the scanner package so the standalone zipapp has no
third-party graph dependency. Central graph analysis remains in GraphService.
"""

from engineering_intelligence.scanner.reporting import (
    install_agent_instructions,
    render_snapshot_report,
    write_snapshot_report,
)

__all__ = [
    "install_agent_instructions",
    "render_snapshot_report",
    "write_snapshot_report",
]
