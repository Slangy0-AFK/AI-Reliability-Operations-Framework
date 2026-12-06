# Remaining blockers

| Blocker | Concrete remaining requirement |
|---|---|
| Complete 15x and 300K qualification | Extend the bounded memory/RAG runner to all actual components and required retrieval categories; validate full-run resumption and capacity on the intended host. |
| Pretrained Zeta model | The pinned model and tokenizer passed a short Zeta/reference-logit pilot. The runner and RAG limits are configurable (default 128 total tokens) within the 8,192-token native context and conservative resource/work proxies; only short input has been tested. Quadratic attention and the proxies do not establish long-context retrieval or safe capacity. |
| Full live ecosystem | A bounded extractive rehearsal now verifies versioned events through Framework, Recall and actual RAG audit, including restart; propagation into Zeta, MathMesh and Stability remains unverified. Complete workload, health, failures and recovery across every component remain blocked. Extractive RAG is not an LLM. |
| Energy | A new versioned project simulation and optional framework adapter pass bounded tests; it is not the documented workbook, and real validation inputs, detailed equipment/outage models and facility telemetry remain unavailable. |
| Resource/recovery | The cooperative sampled process-tree supervisor and bounded RAG restart pilot are partial. A controlled lost-response probe against actual MathMesh found one audit row and verified its chain; write outcomes can still be ambiguous, requiring retained receipts and manual reconciliation. Hard isolation, container accounting, in-flight cancellation, full distributed idempotency and authenticated checkpoints remain. |
| Action audit | Instrument every required internal action, permission and transfer; persist appropriate sanitized outputs/configuration, costs, retries and checkpoint references across services. |
| Comparisons | A matched-validation pretrained cached/replay mode was implemented and unit-tested, but not yet measured live. Establish equivalent per-repository and full-system baselines; measure overhead, resources and defensible cost/energy boundaries. |
| Installation | A clean pinned pretrained service environment and combined one-request pilot passed; reconcile Recall's historical Zeta/MathMesh revisions and verify a clean complete stack at the target revisions. No live external provider credentials were requested or used. |
| Security | Opt-in memory read policy and per-agent RAG HTTP bearer checks were added; they are not database isolation or production deployment security. Prompt-injection model enforcement, high-load distributed authorization, component failures and adversarial recovery remain unqualified. |
| Capacity | Establish dedicated host allocation and empirical storage/CPU/RAM forecasts for the actual combined workload. Current host is shared and has no swap. |

No external facilities, production credentials, paid services or actual energy
telemetry were available or invented. These blockers are not passed tests.

An incremental exact-key framework-memory-to-RAG-to-Recall path, resumable
synthetic workload, cooperative resource supervisor and bounded comparison
primitives were added later. They reduce prerequisites but do not remove the
full-system blockers above. See [memory integration status](MEMORY_INTEGRATION_STATUS.md)
and [integrated memory workload](INTEGRATED_MEMORY_WORKLOAD.md).
