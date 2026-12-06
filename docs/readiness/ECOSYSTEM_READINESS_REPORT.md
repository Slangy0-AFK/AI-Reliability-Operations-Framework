# Ecosystem readiness report

**Later update:** The pinned pretrained-model pilot and a bounded combined
live path have since been added; the complete qualification remains unready.
See [memory integration status](MEMORY_INTEGRATION_STATUS.md). The measurements
below remain the original readiness snapshot.

**Decision: NOT READY for the complete qualification.** This work enables
bounded tests and isolated live probes, not a fully connected or fully traced
ecosystem. No full 300,000-step or 15x qualification was started in this task.
Neither production readiness nor savings are established.

## What changed

* Installed a clean Python 3.12 RAG HTTP test stack and Node server/test
  dependencies; PostgreSQL ran in a disposable, loopback-only container.
* Fixed Recall's MathMesh health compatibility, split-half rotary embedding
  and cached position handling. Added an explicitly opt-in synthetic local
  model runner; see [model runner](ZETA_MODEL_RUNNER_REPORT.md).
* Added framework-owned sampled host metrics, Stability advisory input,
  sequential SQLite action journaling, and paired comparison infrastructure.
  These are opt-in libraries, not automatic orchestration or full isolation.
* Demonstrated actual Recall-to-RAG and Recall-to-MathMesh calls **separately**,
  with temporary credentials and databases.
* Added [reproducible service setup and probes](FULL_QUALIFICATION_RUN_GUIDE.md)
  and the reports linked below. Existing experiments and pre-existing uncommitted
  framework work were not replaced.

## Repositories actually inspected

| Repository | Branch used | Revision |
|---|---|---|
| Framework | `development/ecosystem-qualification-readiness` | Parent `4f8ee3881747dcd18aefa19d216d3222694ea2b7`; use `git rev-parse HEAD` for this report's commit |
| Recall/DeepTrace | `development/ecosystem-qualification-readiness` | `3d805a00c5329452ee7e7cb561f51a403718864c` |
| Zeta Scaling Toolkit | `main` | `e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c` |
| System-Stability-Toolkit | `main` | `9e7a254ee9607b23ae35b756110d3713ad0dac45` |
| Self-Sustaining Energy | `main` | `c21cd55ca67bca0a9f84ca40750dc5b5a638f38f` |
| MathMesh Governor | `main` | `1f739e8d8b971fa5cee5bd847513c5db4afd73a3` |
| Deterministic RAG Governor | `main` | `7eee42bc77757e8a23138b9b65c8a1072c88ca9d` |

These are tested checkouts, not all the historical pins in Recall's experiment
configuration or `requirements.txt`. Those historical configurations were
preserved; use explicit source paths and see the dependency report.

## Measured bounded checks

| Check | Result | Scope |
|---|---|---|
| Framework working tree | 50 passed, 11 subtests, 0 skipped | Includes pre-existing uncommitted user work; not evidence that it is included in this commit. |
| Framework staged snapshot | 36 passed, 11 subtests, 0 skipped | Archived staged tree, independent of the pre-existing uncommitted work. |
| Recall selected tests | 82 passed, 1 skipped | Live dual-service test skipped because both endpoints were not configured simultaneously. |
| Zeta selected tests | 92 passed | Attention, grouped attention, cache/recovery, retrieval and position tests; not a long-context run. |
| Stability toolkit suite | 8 passed | Toolkit's actual advisory functions. |
| RAG suite | 6 passed, 1 deprecation warning | Executed in a disposable source copy; existing tests include synthetic/fake adapters. |
| MathMesh unit suite | 68 passed, 0 skipped | Disposable PostgreSQL; S3 tests use a test client, not live S3. |
| Live probes | RAG and MathMesh passed separately | Real HTTP services and Recall adapters; RAG's retrieval and answer are synthetic/extractive. |

An initial MathMesh test attempt had 63 passes, 1 failure (missing S3 SDK)
and 3 skipped database tests. Installing the exact S3 client and using temporary
PostgreSQL produced the passing result above. The first RAG service attempt
failed because the virtualenv interpreter symlink was resolved to system
Python; subsequent probes preserved the symlink and passed. Details and raw
local evidence are described in [dependencies](DEPENDENCY_INSTALLATION_REPORT.md).

## Resource requirements and limitations

Observed at preflight: 2 affinity CPUs, about 3.9-4.2 GiB available host RAM,
no swap and 17 GiB free disk on a shared host. The clean minimal service
environment used 83 MiB excluding the cached PostgreSQL image (420 MB).
The prior, different synthetic 300K run used approximately 94 MiB for its
journal, state and exported output; this is **not** a capacity estimate for
the requested full ecosystem. Size a representative full-action workload,
models, databases, logs and retained checkpoints empirically, add headroom and
stop thresholds, and reserve dedicated CPU/RAM/disk before scheduling.

[Blocked capabilities](BLOCKED_CAPABILITIES.md) lists the exact outstanding
engineering and external requirements. See [integration status](INTEGRATION_STATUS_REPORT.md),
[live services](LIVE_SERVICE_STATUS.md), [energy](ENERGY_INTERFACE_REPORT.md),
[stability](STABILITY_RECOVERY_REPORT.md), [mathematics](MATHEMATICAL_INTEGRATION_REPORT.md),
[baselines](BASELINE_READINESS_REPORT.md), and [tracing](ACTION_TRACING_REPORT.md).
