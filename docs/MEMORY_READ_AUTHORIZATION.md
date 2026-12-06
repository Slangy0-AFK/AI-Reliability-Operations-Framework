# Opt-in memory read authorization

`MemoryStore` reads are unrestricted by default for compatibility, even when
write authorization is configured. To enforce reads on an individual instance,
configure an authorization callback and enable read checks:

```python
from ai_reliability.memory import MemoryStore
from ai_reliability.security import PolicyEngine

policy = PolicyEngine(frozenset({"memory.read"}))
store = MemoryStore(
    "memory.sqlite3",
    authorize=lambda action, actor, approved: policy.authorize(actor, action, approved=approved),
    authorize_reads=True,
)
record = store.get("key", actor=authenticated_actor)
```

The application must obtain `authenticated_actor` from its own trusted
authentication boundary. The callback must return `None` on success and raise
on denial; missing actors, missing callbacks, and non-`None` callback returns
are rejected. Checks occur before looking up data, including missing keys.
The same keyword-only `actor` and `approved` arguments are available for
`versions`, `conflicts`, `consistency_measurement`, `resource_measurement`,
`search`, `load_session`, and `restore`.

For an already-constructed `ReliabilityFramework`, configure its policy to
allow `memory.read`, then call `framework.memory.enable_read_authorization()`
before exposing the instance to callers. Approval is only meaningful when
supplied by a trusted caller; a request's own approval flag is not proof.

This is an in-process policy hook, not service authentication, row-level
authorization, encryption, or a database access boundary. A caller with file
access can read SQLite directly or construct a separate unprotected store.
The policy hook receives no key or query and must be applied to every store
instance that can access sensitive data. The test-only FrameworkMemoryRag adapter
constructs its own unprotected store and does not propagate caller identity;
Recall/RAG service calls are not authenticated by this mechanism. Do not expose
that integration to untrusted clients or sensitive data without a trusted
authentication/authorization boundary and an identity-propagating adapter.
