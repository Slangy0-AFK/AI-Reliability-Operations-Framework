# Threat model

## Assets and trust boundaries

Assets include local memory, checkpoints, coordination state, audit records, evaluation output, configuration, and any data supplied to existing AI systems. Untrusted inputs include user text, retrieved documents, imported files, agent-produced content, and external tool results. The library treats provenance labels as caller assertions, not verified claims.

## Controls provided

- Tool authorization is explicit allowlist-based and denies by default.
- When using the composed framework, memory writes, session changes, checkpoints, and deletion also pass through the configured policy engine.
- Configured sensitive operations can require a caller-confirmed approval flag.
- Missing actor identity is denied.
- Memory and checkpoint payloads have checksums to detect accidental/tampered contents.
- Audit and structured logging support key-based redaction.
- Data validation quarantines invalid records rather than silently accepting them.
- Agent task claims verify registered permissions, ownership, dependencies, timeout, and bounded attempts.

## Risks not solved

Prompt injection cannot be eliminated by this package. `classify_input` only labels a value trusted/untrusted based on caller input; it does not inspect semantics or isolate instructions. A malicious or compromised caller can bypass the policy if it invokes tools directly or writes SQLite itself. Approval is only meaningful if the host obtains approval from a trusted human and passes `approved=True` only afterward.

Checksums are unkeyed hashes and do not authenticate a writer. Redaction only matches configured dictionary field names, not arbitrary sensitive text. There is no encryption, remote identity provider, process sandbox, secret manager, network policy, distributed lock, or tamper-resistant audit storage.

## Recommended integration safeguards

Enforce `PolicyEngine.authorize` immediately before each actual tool action, use minimal allowlists, require out-of-band approval for high-impact actions, isolate model-provided text from control instructions, validate tool outputs, protect data-directory permissions/backups, and define retention explicitly. Treat all generated evaluation results as scoped to the exact checks and environment that ran.
