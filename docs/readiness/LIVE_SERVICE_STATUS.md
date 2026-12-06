# Isolated live-service status

The probe runs real services bound to `127.0.0.1`, not production services.
It generates temporary test-only credentials, databases and ports, checks
health before calling, verifies results, then stops the service and container.
Neither service is left running.

The retained synthetic probe outputs are
[RAG](../../qualification/evidence/rag-live.json) and
[MathMesh](../../qualification/evidence/mathmesh-live.json).

* **RAG:** actual HTTP service at `7eee42bc77757e8a23138b9b65c8a1072c88ca9d`
  passed health and readiness. An unauthorized admin operation returned 403;
  Recall's governed request returned `released=true` and a matching audit row
  was found; the direct test answer matched its synthetic source exactly.
  The configured backend is this task's synthetic lexical retrieval
  and extractive answer, not the repository's LLM stack or an external model.
  The service does not expose source identifiers in Recall's response.
* **MathMesh:** actual HTTP service at
  `1f739e8d8b971fa5cee5bd847513c5db4afd73a3` with temporary PostgreSQL
  passed health. An unauthorized audit request returned 401; Recall wrote a
  correlated authenticated observation; the matching database row and
  one-row audit chain were verified. The service and database were stopped afterward.

The probes ran separately, not as one simultaneous distributed transaction.
They do not establish end-to-end shared trace propagation, production-grade
authentication, network isolation, resilience, or access to deployed services.
See [run guide](FULL_QUALIFICATION_RUN_GUIDE.md) for executable commands.
