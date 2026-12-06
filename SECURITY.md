# Security policy

## Reporting a vulnerability

Do not open a public issue containing exploit details or sensitive data. Use GitHub's private vulnerability reporting for this repository when available. Include affected versions, impact, and a minimal safe reproduction. Do not send credentials, customer data, or production logs.

## Security posture

The policy engine denies tool calls not explicitly allowlisted and supports a caller-controlled approval gate. Audit and structured-log redaction are configurable. Memory integrity checks detect accidental or unauthorized on-disk modification when verified through the API; they are not keyed tamper-proof signatures. Local SQLite data is only as protected as the host account and filesystem.

This library does not execute tools, isolate untrusted code, authenticate remote users, detect prompt injection reliably, or make a model safe. Integrators must enforce authorization at the actual tool boundary, protect local storage, keep secrets out of prompts and logs, and obtain human approval for consequential operations. Review [the threat model](docs/THREAT_MODEL.md) and [limitations](docs/LIMITATIONS.md).
