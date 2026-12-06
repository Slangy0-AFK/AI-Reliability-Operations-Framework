# Deployment and operation

## Local development

```bash
python -m pip install -e .
python examples/quickstart.py
python -m unittest discover -s tests -v
```

Python 3.10+ and a writable local data directory are required. Runtime dependencies are from the standard library. The example uses a temporary directory and does not contact external services.

## Configuration and data

Construct `FrameworkConfig` in application code. `config.example.json` shows the supported fields, but reading/merging configuration files is the application's responsibility. Store the SQLite databases and audit JSONL in a private directory with least-privilege filesystem access. Choose retention deliberately; `retention_days=None` disables memory expiry, and `purge_expired()` performs explicit cleanup.

## Production integration checklist

- Enforce policy at the tool execution boundary, not just before planning.
- Obtain human approval through a trusted host workflow; do not infer it from model output.
- Set explicit retention and redaction fields; audit logs may still contain sensitive information in unredacted fields.
- Back up and restore local SQLite files using a tested procedure.
- Make task handlers idempotent and reconcile external effects after retries/timeouts.
- Export health/metrics/traces to a monitoring system; built-in telemetry is in-process only.
- Supply measured usage and organization-approved rates to `CostMeter`.
- Run an evaluation suite against the deployment's own integration and record unverified areas.
- Review [SECURITY.md](../SECURITY.md), [threat model](THREAT_MODEL.md), and [limitations](LIMITATIONS.md).

No horizontal scaling, HA, encrypted-at-rest storage, or service-level objective is provided by this package.
