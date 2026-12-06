# System-Stability Toolkit integration

**Inspected:** `main` at
[`9e7a254ee9607b23ae35b756110d3713ad0dac45`](https://github.com/Slangy0-AFK/System-Stability-Toolkit/commit/9e7a254ee9607b23ae35b756110d3713ad0dac45).

The repository exposes a Python CLI that recommends bounded buffer, parallel
task, and task-size limits. Recall's adapter can invoke its advisory and collect
local resource snapshots. Recommendations are not applied automatically and
do not establish workload safety, fault probability, thermal health, or
stability guarantees. Recall's real harness run returned `BLOCKED` because a
local checkout was not configured.
