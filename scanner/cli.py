from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone

from engineering_intelligence import __version__
from engineering_intelligence.scanner.bundle import partition_snapshot, serialise, write_bundles
from engineering_intelligence.scanner.config import load_config, write_default_config
from engineering_intelligence.scanner.git import is_repository
from engineering_intelligence.scanner.publish import PublishError, publish
from engineering_intelligence.scanner.reporting import (
    install_agent_instructions,
    write_snapshot_report,
)
from engineering_intelligence.scanner.scan import RepositoryScanner


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="engineering-intelligence",
        description="Scan a repository into a permission-aware semantic context bundle.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    init = commands.add_parser("init", help="Create a repository context configuration")
    init.add_argument("--repo", default=".")
    init.add_argument("--force", action="store_true")

    doctor = commands.add_parser("doctor", help="Validate repository and scanner configuration")
    doctor.add_argument("--repo", default=".")

    for name in ("scan", "bootstrap"):
        scan = commands.add_parser(name, help="Scan and optionally publish repository context")
        scan.add_argument("--repo", default=".")
        scan.add_argument("--full", action="store_true", help="Ignore the incremental hash cache")
        scan.add_argument("--output", default="")
        scan.add_argument("--endpoint", default="")
        scan.add_argument("--publish", action="store_true")
        scan.add_argument("--token", default=os.getenv("CONTEXT_ENGINE_TOKEN", ""))
        scan.add_argument("--hmac-key-id", default=os.getenv("CONTEXT_ENGINE_KEY_ID", ""))
        scan.add_argument("--hmac-secret", default=os.getenv("CONTEXT_ENGINE_HMAC_SECRET", ""))
        scan.add_argument("--max-segment-bytes", type=int, default=10_000_000)
        scan.add_argument("--max-segment-chunks", type=int, default=5_000)
        scan.add_argument("--json", action="store_true")
        scan.add_argument(
            "--report",
            action="store_true",
            help="Write a local permission-neutral structural GRAPH_REPORT.md",
        )
        scan.add_argument("--report-output", default="")

    okf = commands.add_parser("okf", help="Work with Open Knowledge Format v0.2 bundles (installed package)")
    okf_commands = okf.add_subparsers(dest="okf_command", required=True)
    okf_validate = okf_commands.add_parser("validate", help="Validate an OKF v0.2 bundle directory")
    okf_validate.add_argument("--bundle", required=True)
    okf_validate.add_argument("--json", action="store_true")

    agent = commands.add_parser("agent", help="Install graph-first instructions for coding agents")
    agent_commands = agent.add_subparsers(dest="agent_command", required=True)
    install = agent_commands.add_parser("install", help="Add managed instructions to AGENTS.md or CLAUDE.md")
    install.add_argument("--repo", default=".")
    install.add_argument("--target", choices=("agents", "claude"), default="agents")
    return parser


def _doctor(repo: str) -> int:
    try:
        config = load_config(repo)
    except Exception as exc:
        print(f"configuration: FAIL ({exc})")
        return 2
    checks = {
        "python_3_11_plus": sys.version_info >= (3, 11),
        "git_available": shutil.which("git") is not None,
        "repository_detected": is_repository(config.root),
        "config_present": config.config_path.exists(),
        "repository_id": bool(config.repository_id),
        "classification_valid": config.classification in {"PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"},
    }
    for name, passed in checks.items():
        print(f"{name}: {'PASS' if passed else 'WARN'}")
    print(f"root: {config.root}")
    print(f"repository_id: {config.repository_id}")
    print(f"classification: {config.classification}")
    return 0 if checks["python_3_11_plus"] and checks["repository_id"] else 2


def _run_scan(args: argparse.Namespace) -> int:
    if args.command == "bootstrap":
        write_default_config(args.repo)
    config = load_config(args.repo)
    scanner = RepositoryScanner(config)
    snapshot = scanner.scan(full=args.full)
    default_name = (
        f"{config.repository_id.replace('/', '_')}-{snapshot['repository']['commit'][:12]}-"
        f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.context.json.gz"
    )
    output = args.output or str(config.root / ".git" / "engineering-intelligence" / "bundles" / default_name)
    segments = partition_snapshot(
        snapshot,
        max_raw_bytes=args.max_segment_bytes,
        max_chunks=args.max_segment_chunks,
    )
    bundles = write_bundles(segments, output)
    report_path = None
    if args.report:
        report_output = args.report_output or str(
            config.root / ".engineering-intelligence" / "GRAPH_REPORT.md"
        )
        report_path = write_snapshot_report(snapshot, report_output)

    result: dict = {
        "status": "built",
        "snapshot_id": snapshot["snapshot_id"],
        "repository_id": config.repository_id,
        "bundles": [
            {"path": str(path), "sha256": digest}
            for path, digest in bundles
        ],
        "segments": len(segments),
        "statistics": snapshot["scan_statistics"],
    }
    if report_path is not None:
        result["graph_report"] = str(report_path)
    endpoint = args.endpoint or config.endpoint
    if args.publish:
        if not endpoint:
            print("--publish requires --endpoint, CONTEXT_ENGINE_ENDPOINT or [publish].endpoint", file=sys.stderr)
            return 2
        receipts = []
        try:
            for segment in segments:
                receipts.append(
                    publish(
                        endpoint,
                        serialise(segment),
                        token=args.token,
                        hmac_key_id=args.hmac_key_id,
                        hmac_secret=args.hmac_secret,
                    )
                )
        except PublishError as exc:
            print(str(exc), file=sys.stderr)
            print("Bundles retained for retry:", file=sys.stderr)
            for path, _ in bundles:
                print(f"  {path}", file=sys.stderr)
            return 3
        result["status"] = "published"
        result["receipts"] = receipts
    scanner.persist_state()
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"Repository: {config.repository_id}")
        print(f"Snapshot:   {snapshot['snapshot_id']}")
        print(f"Bundles:    {len(bundles)}")
        for path, digest in bundles:
            print(f"  {path}  {digest}")
        stats = snapshot["scan_statistics"]
        print(f"Chunks:     {stats['chunks']} ({stats['changed_files']} changed files)")
        print(f"Memories:   {stats.get('memory_candidates', 0)} candidates")
        print(f"Redactions: {sum(stats['redactions'].values())}")
        if report_path is not None:
            print(f"Graph report: {report_path}")
        if args.publish:
            print("Published:   yes")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "init":
            path = write_default_config(args.repo, force=args.force)
            print(path)
            return 0
        if args.command == "doctor":
            return _doctor(args.repo)
        if args.command == "agent":
            path = install_agent_instructions(args.repo, args.target)
            print(path)
            return 0
        if args.command == "okf":
            try:
                from engineering_intelligence.okf.io import load_bundle_directory
                from engineering_intelligence.okf.parser import validate_bundle
            except ImportError as exc:
                raise RuntimeError(
                    "OKF validation requires the installed engineering-intelligence-platform package"
                ) from exc
            bundle = load_bundle_directory(args.bundle)
            report, _ = validate_bundle(bundle)
            if args.json:
                print(report.model_dump_json(indent=2))
            else:
                print(f"OKF v{report.okf_version}: {'PASS' if report.conformant else 'FAIL'}")
                print(f"Concepts: {report.concept_count}")
                for issue in report.issues:
                    print(f"{issue.severity.upper()}: {issue.path}: {issue.message}")
            return 0 if report.conformant else 2
        return _run_scan(args)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"engineering-intelligence: {exc}", file=sys.stderr)
        return 2
