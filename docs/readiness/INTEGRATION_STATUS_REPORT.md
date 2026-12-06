# Integration status

**Later update:** A single test-only synthetic fact has now passed through
framework memory, Recall, real RAG, the pretrained Zeta runner, Stability
advisory and an authenticated MathMesh audit write. See
[memory integration status](MEMORY_INTEGRATION_STATUS.md) for evidence and
remaining limits. The table below describes the earlier readiness snapshot.

| Path | Evidence | Limit |
|---|---|---|
| Framework to Stability | Real CLI adapter registered when configured; framework test and sampled-resource advisory passed | Advisory only, not host enforcement. |
| Recall to Zeta | Real attention/cache primitives and injected local runner passed synthetic pilot | Not automatically wired into the full harness; pretrained execution unavailable. |
| Recall to MathMesh | Live health and authenticated audit write, chain verification | Isolated test deployment, not a production service. |
| Recall to RAG | Live health/readiness and governed synthetic query with correlated audit | Synthetic lexical retrieval/extractive generation, no LLM or source identifiers. |
| Mathematical foundation | Framework helpers and paired comparison pilot | Not connected to all repositories; MathMesh's distinct parity function was independently exercised. |
| Energy project | Inspected engineering documents and templates | No executable project API; no actual integration. |
| End-to-end | Not established | Both services were not tested together; shared native event contract and full combined workflow remain missing. |

`QualificationJournal` emits framework events and measurements when supplied
the framework's `EventBus` and `Metrics`; `HostMonitor` can use the same
instances. They are not registered automatically, do not instrument every
module, and are not a cross-repository event protocol. The existing shared
adapter registry and framework configuration remain unchanged. The live probes
use Recall's existing opt-in configuration and error handling rather than
modifying services. See [live details](LIVE_SERVICE_STATUS.md) and
[blocked capabilities](BLOCKED_CAPABILITIES.md).
