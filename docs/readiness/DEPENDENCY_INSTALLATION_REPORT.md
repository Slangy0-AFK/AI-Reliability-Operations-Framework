# Dependency installation

**Later update:** a separate Python 3.12 environment was clean-installed using
`qualification/setup_pretrained.sh`, passed `pip check`, and ran the bounded
combined pretrained probe. The authenticated extractive resume pilot used the
local RAG and Recall commits documented in
[integrated memory workload](INTEGRATED_MEMORY_WORKLOAD.md). This does not
reconcile the historical revisions described below or install every optional
provider stack.

The clean Python 3.12.3 isolated HTTP environment used
[`requirements-rag-lock.txt`](../../qualification/requirements-rag-lock.txt)
including FastAPI 0.115.6, Pydantic 2.10.6, uvicorn 0.34.0 and pytest 9.2.0.
`pip check` reported no broken requirements. The separate locked Node
environment uses Node 24.22.2, npm 11.19.1, pg 8.13.1, tsx 4.23.15 and
`@aws-sdk/client-s3` 3.1164.0, installed using `npm ci`; the MathMesh service
and complete unit suite ran with it. npm warned that esbuild's postinstall
script was not approved; the actual TypeScript service and tests nevertheless
ran. Python lock versions are pinned but do not include package hashes.

The host Python lacked `ensurepip`. The setup script creates a pip-free venv,
then uses system pip's `--python` to install pip 24.0 and the lock. A final
installation into entirely new directories succeeded; this is a minimal
service/test stack, **not** the complete RAG LangChain, Chroma or model-provider
stack. See [setup instructions](FULL_QUALIFICATION_RUN_GUIDE.md).

Recall and Zeta were exercised with an existing Python 3.14.2 environment
containing torch 2.15.0+cpu and psutil 7.2.2, plus isolated pytest and other
test dependencies. A fresh complete installation of their model stack was not
verified. Recall's requirements pin Zeta at `0a1446938a600eeb5c449a185a48b4350af8cf8e`,
while the experiment configuration references `67d1a34a1ac35d9ea7894ffd9354d5e4e5b7d36b`;
these checks instead used source checkout `e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c`
via `PYTHONPATH`. MathMesh also differs from the historic experiment pin.
Reconcile and lock a single supported complete-stack manifest before the
full run; these checks do not prove the historical pinned stack.

The first RAG probe failed because resolving the venv interpreter symlink
selected system Python, which lacked dependencies. It was repaired by keeping
the venv path; a later clean-install live probe passed. Initial MathMesh unit
tests failed on a missing S3 client and skipped three database tests; the
added locked client and disposable PostgreSQL enabled 68 passes, no skips.
The RAG golden test writes `report.json`; it was run only in an archived copy.

Full test logs from this execution remain under the local session's
`files/ecosystem-readiness/evidence/`; they are not portable. The committed
`qualification/evidence/` contains the live probe and synthetic pilot JSON.
Re-run the documented commands to collect test evidence on the target machine.
