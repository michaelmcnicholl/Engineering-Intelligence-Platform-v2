from __future__ import annotations

import subprocess
from pathlib import Path

from engineering_intelligence.scanner.config import load_config, write_default_config
from engineering_intelligence.scanner.scan import RepositoryScanner


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_repository_scanner_is_incremental_and_skips_sensitive_files(tmp_path):
    repo = tmp_path / "payments"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "developer@example.com")
    _git(repo, "config", "user.name", "Developer")
    (repo / "payment.py").write_text(
        "import hashlib\n\ndef authorise(card):\n    return hashlib.sha256(card.encode()).hexdigest()\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text("# Payments\nOwner developer@example.com\n", encoding="utf-8")
    (repo / ".env").write_text("PASSWORD=do-not-upload-this-secret\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "PAY-123 add authorisation")
    write_default_config(repo)
    config = load_config(repo)
    scanner = RepositoryScanner(config)

    first = scanner.scan(full=True)
    scanner.persist_state()
    assert any(chunk["resource_id"].endswith("#authorise") for chunk in first["chunks"])
    assert all(chunk.get("path") != ".env" for chunk in first["chunks"])
    assert "PAY-123" in first["source_references"]["jira_keys"]
    assert any("[EMAIL_REDACTED]" in chunk["content"] for chunk in first["chunks"])

    second_scanner = RepositoryScanner(config)
    second = second_scanner.scan(full=False)
    assert second["scan_statistics"]["changed_files"] == 0
    assert len(second["chunks"]) == 1  # repository overview remains current

    (repo / "payment.py").write_text("import hashlib\n", encoding="utf-8")
    third_scanner = RepositoryScanner(config)
    third = third_scanner.scan(full=False)
    assert any(resource.endswith("#authorise") for resource in third["deleted_resources"])


def test_repository_scanner_extracts_memory_candidates(tmp_path):
    repo = tmp_path / "memory-repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "developer@example.com")
    _git(repo, "config", "user.name", "Developer")
    (repo / "docs" / "adr").mkdir(parents=True)
    (repo / "docs" / "adr" / "0001-retries.md").write_text(
        "# ADR 0001: Asynchronous retries\n\n## Status\nAccepted\n\n"
        "## Context\nSynchronous retries created duplicate payments.\n\n"
        "## Decision\nUse asynchronous idempotent retries.\n\n"
        "## Consequences\nConsumers must provide idempotency keys.\n",
        encoding="utf-8",
    )
    (repo / "CODEOWNERS").write_text("* @payments-team\n", encoding="utf-8")
    (repo / "openapi.yaml").write_text(
        "openapi: 3.0.0\ninfo:\n  title: Payment API\npaths:\n  /payments:\n    post:\n"
        "      operationId: createPayment\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "PAY-101 add architecture memory")
    write_default_config(repo)
    scanner = RepositoryScanner(load_config(repo))
    snapshot = scanner.scan(full=True)
    types = {candidate["memory_type"] for candidate in snapshot["memory_candidates"]}
    assert {
        "repository_profile",
        "architecture_decision",
        "ownership",
        "interface_contract",
    }.issubset(types)
    adr = next(
        candidate
        for candidate in snapshot["memory_candidates"]
        if candidate["memory_type"] == "architecture_decision"
    )
    assert "asynchronous idempotent retries" in adr["summary"].lower()


def test_servicenow_reference_detection_is_explicit_or_prefix_controlled():
    from engineering_intelligence.scanner.scan import _extract_servicenow_incidents

    url = "https://example.service-now.com/incident.do?sysparm_query=number=INC0012345"
    assert _extract_servicenow_incidents(url, []) == {"INC0012345"}
    assert _extract_servicenow_incidents("Related to INC0098765", ["INC"]) == {"INC0098765"}
    assert _extract_servicenow_incidents("Random INC0098765", []) == set()
