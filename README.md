# Engineering Intelligence Platform

> Governed organisational memory and task-specific context for AI-assisted software delivery.

## What it does

The platform connects source code, work items, documentation, incidents, architecture decisions, contracts and ownership into reusable engineering intelligence. It gives engineers and software-delivery agents a permission-aware Context Manifest instead of an unbounded document dump.

The v1.2 runtime is built around five stable interfaces:

- `ContextEngine.build()` assembles generation or verification context.
- `MemoryService` creates and consolidates evidence-backed organisational memory.
- `SkillRegistry.execute()` exposes independently executable capabilities.
- `GraphService` provides permission-aware report, explain, path and query operations.
- `EngineeringIntelligenceClient` gives local and remote agents the same SDK interface.

## Key capabilities

- Incremental repository scanning and signed snapshot publication
- Deterministic AST chunks, rationale nodes and evidence-labelled dependency relationships
- Architecture decision, ownership, contract and standard extraction
- Organisational memory with confidence, evidence, history and supersession
- Generation and verification context profiles
- Identity-aware access control and sensitive-data redaction
- Explainable Context Quality scoring
- Tiered model routing and token budgeting
- Connector registry for central source enrichment
- Graph Intelligence with communities, centrality, auditable paths and Python SDK
- Tamper-evident audit records
- Optional REST and MCP transports

## Architecture

```text
Engineering sources
        ↓
Repository scanner + connector registry
        ↓
Documents, graph and organisational memory
        ↓
ContextEngine + policy + redaction + quality
        ↓
Context Manifest
        ↓
Engineers, coding agents, test agents and review agents
```

See [the v1 architecture](docs/ARCHITECTURE_V1.md), [Graph Intelligence](docs/GRAPH_INTELLIGENCE.md), [domain language](CONTEXT.md) and [ADRs](docs/adr/).


## GitHub repository setup

This source tree is intentionally GitHub-ready: generated `dist/` artefacts, local databases, caches and secrets are excluded through `.gitignore`, and CI is defined in `.github/workflows/ci.yml`.

See [GITHUB_SETUP.md](GITHUB_SETUP.md) for the exact push and release workflow.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

## Run

```bash
uvicorn engineering_intelligence.api.main:app --reload
```

Open `http://localhost:8000/docs`.

## Scan a repository

```bash
engineering-intelligence bootstrap \
  --repo /path/to/repository \
  --output repository.context.json.gz \
  --report
```

Publish to the central platform:

```bash
engineering-intelligence bootstrap \
  --repo "$CI_PROJECT_DIR" \
  --publish \
  --endpoint "$CONTEXT_ENGINE_ENDPOINT"
```

## Build context through the SDK

```python
from engineering_intelligence.sdk import EngineeringIntelligenceClient, HttpAdapter

client = EngineeringIntelligenceClient(
    HttpAdapter(
        base_url="https://engineering-intelligence.example",
        token="short-lived-token",
    )
)

manifest = client.context({
    "task": "Add idempotency to order submission",
    "profile": "generation",
    "repository": "orders/api",
})

print(manifest.quality.overall_score)
```

## Navigate the repository graph

Generate a local graph report and install graph-first instructions for coding agents:

```bash
engineering-intelligence scan --repo . --full --report
engineering-intelligence agent install --repo . --target agents
```

Query the central, permission-aware graph through the SDK:

```python
path = client.graph_path({
    "from_resource_id": "repo:orders/api:src/order.py#process_order",
    "to_resource_id": "repo:orders/api:src/retry.py#retry_policy",
})
```

## Built-in Skills

- `context.build`
- `graph.report`
- `graph.explain`
- `graph.path`
- `graph.query`
- `memory.brief`
- `memory.maintain`
- `okf.validate`
- `okf.import`
- `okf.export`

See [Skills Runtime](docs/SKILLS.md).

## Validate

```bash
pytest -q
ruff check engineering_intelligence tests scripts
python -m compileall -q engineering_intelligence
```

## Reference deployment boundary

SQLite is the local/reference persistence adapter. Enterprise deployments should provide approved identity, object, graph, search, KMS, DLP, SIEM and event-streaming implementations behind the documented interfaces.

## Open Knowledge Format (OKF)

Version 1.2 adds **Open Knowledge Format v0.2** as a portable knowledge interchange boundary. The platform can validate, import and export Markdown + YAML knowledge bundles while preserving provenance, verification, lifecycle and cross-links.

```text
OKF bundle → validate → permission boundary → documents + memory + graph → AI context
```

```bash
engineering-intelligence okf validate --bundle ./knowledge
```

Central APIs: `POST /v1/okf/validate`, `POST /v1/okf/import`, and `POST /v1/okf/export`. Skills: `okf.validate`, `okf.import`, and `okf.export`. See `docs/OPEN_KNOWLEDGE_FORMAT.md`.

OKF trust metadata is advisory and never replaces enterprise access control. Attested Computation contracts are parsed and validated, but are not automatically executed.

