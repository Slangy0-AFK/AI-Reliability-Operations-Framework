# Changelog

## Unreleased

- Add structured integration qualification with explicit blocked, partial,
  untested, advisory, and experimental outcomes.
- Bridge to Recall's existing DeepTrace/four-system harness in non-writing mode
  and preserve its detailed report and historical evidence.
- Add sourced energy-reading metadata and configured-rate cost integration;
  keep the Self-Sustaining Energy project-code connection visibly blocked.
- Document inspected repository revisions, integration boundaries, and
  individual adapter limitations.
- Add bounded local SQLite/text and allow-listed JSON GET connectors, attributed
  event import, a simulated hourly energy dispatch planner, policy-enforced
  sequential workflows, and a loopback-only dashboard with JSON/CSV exports.
- Add synthetic energy and dashboard/workflow examples and document the new
  boundaries, assumptions, and limitations.

## 0.1.0 - 2026-12-06

- Initial local-first framework: SQLite memory and coordination, security policy/audit, CSV/JSON validation, reliability controls, telemetry primitives, configurable cost measurement, governance ledger, evaluation runner, examples, and documentation.
- External database/API/document/event-stream connectors, direct project-specific adapters outside the Recall harness, production telemetry exporters, and enterprise control-plane features remain out of scope; see `docs/LIMITATIONS.md`.
