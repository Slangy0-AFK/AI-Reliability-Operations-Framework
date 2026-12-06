# Zeta Scaling Toolkit integration

**Inspected:** `main` at
[`e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c`](https://github.com/Slangy0-AFK/zeta-scaling-toolkit/commit/e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c).

The public Python package exposes experimental attention, grouped-query
attention, positional/cache utilities, and checkpoint/provenance helpers. The
Recall `ZetaToolkitAdapter` exercises a bounded component probe through the
existing Recall harness; it does not establish long-range retrieval quality.
The real harness run at Recall commit `b5d516ea0e5a36156e716d29cb39a26d8c88d613`
reported this component `BLOCKED` because a Zeta checkout was not configured.
The framework does not rerun the historical 100K experiment or claim training
improvements.
