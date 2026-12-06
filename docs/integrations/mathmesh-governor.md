# MathMesh Governor integration

**Inspected:** `main` at
[`1f739e8d8b971fa5cee5bd847513c5db4afd73a3`](https://github.com/Slangy0-AFK/mathmesh-governor/commit/1f739e8d8b971fa5cee5bd847513c5db4afd73a3).

MathMesh is a self-hosted Node.js/PostgreSQL application, not a Python math
library. Its public `evaluateVoteParity` operation and `/api/health` are used
by Recall's existing adapter. The health request is read-only; the qualification
bridge disables the optional audit-write flag. This limited connection does not
make MathMesh a shared mathematical foundation or a sandbox. The real Recall
harness run returned `BLOCKED` for MathMesh because no checkout or service was
configured.
