# Security module

The policy engine provides explicit tool allowlisting and approval gates. It fails closed: an absent allowlist entry, missing actor identity, or unconfirmed approval does not authorize an action. `classify_input` records whether data is trusted by its caller; it does not detect or eliminate prompt injection. Callers must keep untrusted content separate from trusted instructions, minimize tool permissions, and require human review for consequential actions.
