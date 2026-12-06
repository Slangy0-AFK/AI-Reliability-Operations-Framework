# Deterministic RAG Governor integration

**Inspected:** `main` at
[`7eee42bc77757e8a23138b9b65c8a1072c88ca9d`](https://github.com/Slangy0-AFK/Deterministic-RAG-Governor/commit/7eee42bc77757e8a23138b9b65c8a1072c88ca9d).

The project exposes read-only `/health` and `/ready` checks and a combined
`POST /govern` operation. The latter can consume agent budget, retrieve
documents, and generate an answer; it is not called by default in this
framework. Recall's adapter reports that retrieval-only, generation-only, and
audit-only endpoints are not exposed. Health success or metadata validation is
not evidence of successful retrieval or grounded answers. The real Recall
harness run returned `BLOCKED` because no service or checkout was configured.
