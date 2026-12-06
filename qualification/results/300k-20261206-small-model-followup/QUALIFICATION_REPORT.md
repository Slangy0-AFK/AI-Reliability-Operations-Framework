# 300K qualification: smaller-model follow-up

**BLOCKED; the 300,000-operation qualification was not run.** A short
three-request RAG probe passed, but the full workload, recovery protocol,
cross-component event propagation and matched full-system baseline are not
implemented or verified. The shared host has no swap and was not allocated
exclusively to this task. Short supervised pilot measurements do not establish
safe capacity for a long integrated run. Historical results were not changed.

## Results

| Criterion | Status | Evidence |
|---|---|---|
| 135M pretrained model / Zeta | PASS, short pilot only | Six- and seven-token logits matched the independent Transformers reference; maximum absolute error 0.000049591064453125. Token checkpoint resume recomputed the prefix. [Evidence](../../evidence/small-pretrained-zeta-pilot.json) |
| Framework / Recall / RAG / Zeta | PASS, short pilot only | Two model-generated answers exactly matched current stored facts, including an update. One absent-fact request was held by the citation gate. All three authenticated requests had one matching RAG audit row and versioned event. [Evidence](../../evidence/small-model-lexical-rag-pilot.json) |
| Recall DeepTrace / pretrained Zeta | FAIL / inconclusive | The raw and chat prompts failed the exact-answer positive control; the negative control produced a false positive. In the 32-token chat test, the positive answer included the right code in a sentence instead of the required code-only answer. The paired retrievals are inconclusive because the positive control failed. [Raw](../../evidence/small-model-deeptrace-raw-pilot.json), [chat 12](../../evidence/small-model-deeptrace-chat12-pilot.json), [chat 32](../../evidence/small-model-deeptrace-chat32-pilot.json) |
| Live retrieval comparison | PASS for sample, not the qualification | Three identical short governed queries took 13.2857 s for recomputed-prefix baseline (0.2258 queries/s) and 4.2624 s for KV-cached execution (0.7038 queries/s), a 3.12x ratio. Outputs, releases and holds matched. Both performed live inference and equivalent final reference checks. Service/model startup, intervening writes and other repositories were excluded. [Baseline](../../evidence/small-model-lexical-rag-replay-equivalent-comparison.json), [optimized](../../evidence/small-model-lexical-rag-cached-comparison.json) |
| 20x full-system target | BLOCKED | No correctness-matched integrated baseline or optimized 300K workload was measured. The sample above does not achieve or prove 20x. |
| 300K memory endurance | BLOCKED | Zero operations of the requested complete integrated workload were executed in this follow-up. Previous partial workloads are not counted. |
| Immediate through near-300K retrieval | BLOCKED | The bounded RAG sample only exercised short, freshly written facts. No requested distance bucket, accuracy, precision, recall or latency percentile was qualified. DeepTrace's 35-token case was inconclusive and is not long-range evidence. |
| Full integration | BLOCKED | This follow-up exercised real Framework memory, Recall, RAG and Zeta in the same RAG path. MathMesh and Stability were not part of this probe; prior separate pilot evidence does not establish full native event propagation. Energy remains simulation-only, with no facility telemetry. |
| Failure recovery | BLOCKED for full run | The short Zeta token checkpoint was checked and resumed by recomputation. No 300K service-interruption, distributed replay or audit-integrity recovery test was completed here. |
| Host resources | PASS for bounded pilots only | The model-backed RAG sample peaked at 1,106,702,336 sampled tree RSS bytes and observed a minimum 3,007,602,688 bytes host available. Each model process had a 2.3 GB virtual-address cap; the supervisor used one thread, 3 GiB startup headroom, a 2 GiB available-memory stop threshold and a 1,600 MiB sampled tree RSS threshold. Sampling cannot provide hard host isolation. CPU, storage growth, recovery overhead and subprocess peaks for 300K remain unmeasured. |

The 135M model has 8,192 native positions, not 300K. Zeta's implementation
materializes quadratic attention scores; external-memory operation distance
is not model-token context distance. SQLite FTS is lexical, not semantic.
The RAG loop gate admits at most three requests per agent in 300 seconds;
this safety policy remains enabled. No credentials, real facility data or
simulated service results were substituted for live integration.

## Verification and revisions

The Framework working-tree suite passed **98 tests and 39 subtests** using
the actual Stability and Energy checkouts; an isolated staged snapshot passed
**84 tests and 39 subtests**. Selected Recall model, DeepTrace
and dataset-position suites passed **54 tests**. An extractive live lexical
probe additionally passed update, deletion and three correlated audit checks.
Full commands, resource settings, model download and reproduction are in
[memory integration status](../../../docs/readiness/MEMORY_INTEGRATION_STATUS.md).
Evidence JSON includes exact commands and sample data; execution success for
DeepTrace does not indicate answer correctness.

Revisions used: Framework parent
`e95ba9139eeeab623353aa863e99a0f132d0cf62` plus the changes accompanying
this report; Recall `ca53080` (its code was identical to the uncommitted code
used by the pilots); RAG `bb708112bc62f811e03d27b63563be2bc203bcd1`;
Zeta `e2c0a01e952ce2eca7e11a21cd0b71e05cb78d6c`; Stability
`9e7a254ee9607b23ae35b756110d3713ad0dac45`; MathMesh
`1f739e8d8b971fa5cee5bd847513c5db4afd73a3`; Energy
`aa22cd7f356c3d546718da5f9cbe49dcdd396345`. The public 135M model and
tokenizer revision is `12fd25f77366fa6b3b4b768ec3050bf629380bac`; artifacts
are SHA-256 verified before loading.

The remaining requirements and earlier results are in the
[blocker list](../../../docs/readiness/BLOCKED_CAPABILITIES.md) and
[previous report](../300k-20261206-recovery-followup/QUALIFICATION_REPORT.md).
