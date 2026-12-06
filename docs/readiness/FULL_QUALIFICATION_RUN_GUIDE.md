# Readiness verification and full-run gate

This guide verifies bounded prerequisites only. **Do not launch a full
qualification yet**: [the full-run blockers](BLOCKED_CAPABILITIES.md) remain.
Use dedicated capacity, synthetic data and new evidence directories. Never
reuse production credentials or overwrite prior results.

For the later pretrained combined pilot, its locked setup, resource guard and
reproduction command, see [memory integration status](MEMORY_INTEGRATION_STATUS.md).
For the later resumable exact-key memory/RAG pilot and its safety limitations,
see [integrated memory workload](INTEGRATED_MEMORY_WORKLOAD.md).

## Repositories and isolated dependencies

Check out the revisions in [`ecosystem-versions.json`](../../qualification/ecosystem-versions.json).
The Recall readiness commit was created locally on its development branch; it
must be made available to a new machine before it can be checked out there.
Run the following from the framework checkout, replacing paths:

```bash
export RAG=/path/to/deterministic-rag-governor
export MATHMESH=/path/to/mathmesh-governor
export RECALL=/path/to/Recall-qualification
export ZETA=/path/to/zeta-scaling-toolkit
export STABILITY=/path/to/System-Stability-Toolkit
export VENV=/path/to/new/readiness-venv
export NODE_DEPS=/path/to/new/readiness-node-deps
PYTHON=python3.12 sh qualification/setup_isolated.sh "$VENV" "$NODE_DEPS"
```

The two destination paths must not exist. Requires Python 3.12 with system pip,
Node >=22, npm, Git, and Docker for MathMesh. Docker must be authorized and
able to run the pinned PostgreSQL image. The setup only installs the locked
minimal RAG/MathMesh service/test dependencies, not all project dependencies.

## Real loopback services

These start actual services separately with temporary synthetic data and
credentials. MathMesh starts a memory/CPU-limited temporary PostgreSQL
container and archives the committed source; no local changes in the MathMesh
checkout are included. Both processes are stopped after the probes.

```bash
PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" qualification/live_services.py rag \
  --repository "$RAG" --recall-repository "$RECALL"
PYTHONDONTWRITEBYTECODE=1 "$VENV/bin/python" qualification/live_services.py mathmesh \
  --repository "$MATHMESH" --node-modules "$NODE_DEPS/node_modules" \
  --recall-repository "$RECALL"
```

RAG uses synthetic lexical/extractive behavior, not a model. Neither command
constitutes a combined ecosystem run. Save stdout to new, access-controlled
evidence files if needed; no production credentials should be supplied.

## Focused tests

```bash
PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
TEST_STABILITY_TOOLKIT_REPO="$STABILITY" \
"$VENV/bin/python" -m pytest -p no:cacheprovider -q tests
```

Recall and Zeta require a separate suitable PyTorch CPU environment; the tested
one was Python 3.14.2, torch 2.15.0+cpu, psutil 7.2.2, pytest 9.2.0 and the
test dependencies recorded in the dependency report. Set `PYTHONPATH` to the
tested source checkouts and `OMP_NUM_THREADS=1 MKL_NUM_THREADS=1`. The pilot:

```bash
PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
PYTHONPATH="$RECALL:$ZETA" /path/to/torch-venv/bin/python qualification/zeta_pilot.py
```

Use the selected Recall and Zeta tests described in the master report, not
the default large-model tests on a low-memory host. The RAG golden test writes
`report.json`: run its suite from a new `git archive` copy, never the original
checkout. MathMesh's complete unit suite needs its locked Node dependencies
and an **exclusive disposable** PostgreSQL database set as
`TOKEN_LEDGER_TEST_DATABASE_URL`; never point it at existing data. The measured
run used `node --import ./tests/register-test-env.js --import tsx --test
--test-concurrency=1 tests/*.test.js` in an archived source copy.

## Journal and monitoring boundaries

For explicitly wrapped actions, create `QualificationJournal` with a new
SQLite path, unique run ID, non-secret configuration and disk threshold.
Supply the framework's `metrics` and `events` for local observability;
`verify()` checks the stored configuration hash, sequence and chain before
resuming. Handle operation failures explicitly and make external writes
idempotent. `HostMonitor` must be sampled by the caller and checked at every
appropriate boundary. It is not a continuous supervisor.

Before any future full run, resolve all blockers, prove the complete pinned
installation on the target host, define the equivalent workloads, reserve
capacity and stop thresholds, validate real end-to-end checkpoint/recovery,
capture all required actions/resources, and run controlled pilots. Obtain
facility telemetry separately if actual energy results are required.
