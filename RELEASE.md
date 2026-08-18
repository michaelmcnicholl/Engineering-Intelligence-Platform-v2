# Release 1.2.0

Engineering Intelligence Platform v1.2.0 adds Open Knowledge Format (OKF) v0.2 interoperability on top of the v1.1 graph-intelligence release.

## Added

- OKF v0.2 parser and conformance validator
- Provenance, trust-tier, lifecycle and staleness derivation
- OKF import into permission-aware documents, organisational memory and graph links
- OKF export from authorised organisational memory
- Attested Computation contract validation without unsafe automatic execution
- `/v1/okf/validate`, `/v1/okf/import`, `/v1/okf/export`
- `okf.validate`, `okf.import`, `okf.export` Skills
- SDK methods for OKF validation, import and export
- `engineering-intelligence okf validate` CLI command
- ADR 0005 and OKF integration guide

## Compatibility

Existing Context Engine, memory, graph, scanner, SDK and compatibility interfaces remain available.
