# Remaining blockers

| Blocker | Concrete remaining requirement |
|---|---|
| Complete 15x and 300K qualification | Build a coordinated, bounded, safe end-to-end runner that exercises all actual components, verifies output and produces full evidence; validate resumption and capacity on the intended host. |
| Pretrained Zeta model | The pinned model and tokenizer passed a short Zeta/reference-logit pilot; its 128-token pilot limit, 8,192-token native context and quadratic attention do not establish long-context retrieval or performance. |
| Full live ecosystem | Run real services concurrently, define a versioned cross-repository event schema/correlation propagation and verify end-to-end transfers, health, failures and recovery. Synthetic RAG is not an LLM. |
| Energy | Provide an executable, versioned energy-project API and validation inputs; actual facility telemetry is additionally necessary for actual measurements. |
| Resource/recovery | Continuous bounded monitoring and process-tree/container accounting, isolation, automatic safe-stop, service recovery, idempotency and authenticated checkpoints remain unimplemented. |
| Action audit | Instrument every required internal action, permission and transfer; persist appropriate sanitized outputs/configuration, costs, retries and checkpoint references across services. |
| Comparisons | Establish equivalent, correctness-validated per-repository and full-system baselines; measure integration overhead, resource and defensible cost/energy boundaries. |
| Installation | Reconcile Recall's historical Zeta/MathMesh revisions with the tested checkouts and clean-install the complete pinned model/RAG stacks. No live external provider credentials were requested or used. |
| Security | Prompt-injection classification is not demonstrated model enforcement; high-load distributed authorization, component failures and adversarial recovery remain unqualified. |
| Capacity | Establish dedicated host allocation and empirical storage/CPU/RAM forecasts for the actual combined workload. Current host is shared and has no swap. |

No external facilities, production credentials, paid services or actual energy
telemetry were available or invented. These blockers are not passed tests.

An incremental exact-key framework-memory-to-RAG-to-Recall path and an
authorized batch-write microbenchmark were added later; they do not remove the
full-system blockers above. See [memory integration status](MEMORY_INTEGRATION_STATUS.md).
