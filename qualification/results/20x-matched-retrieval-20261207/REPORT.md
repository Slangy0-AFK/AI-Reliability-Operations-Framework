# Matched retrieval performance test

**PASS: 20× target achieved.**

This is a three-query retrieval-only comparison over the already-completed
300,000-action baseline's stored memory. It did not repeat the baseline or run
an endurance workload. The actual RAG and Recall services were used in both
modes, with the same three query strings and identical memory records. The
baseline and indexed services used separate copies of that one verified
snapshot; dataset semantic digests matched.

## Result

- Baseline governed-request runtime: **3.146301 s**
  (0.954 requests/s)
- Indexed governed-request runtime: **0.134922 s**
  (22.235 requests/s)
- Speedup (baseline runtime ÷ indexed runtime): **23.319×**
- Correct matching answers: **PASS**
- Indexed source precision not lower: **PASS**
- Measurement: Recall governed request wall time, including local HTTP transport, RAG retrieval, extractive generation, citation decision and RAG audit; excludes setup, capacity wait and MathMesh audit delivery.
- Matching hardware descriptor: **PASS**
  (boot identity recorded separately as `False`).

| Action | Distance (writes) | Baseline latency (s) | Indexed latency (s) | Baseline precision | Indexed precision | Correct |
|---:|---:|---:|---:|---:|---:|---|
| 60002 | 2 | 1.174403 | 0.035874 | 0.250 | 1.000 | PASS |
| 60800 | 1000 | 0.978522 | 0.032209 | 0.250 | 1.000 | PASS |
| 63200 | 4000 | 0.993376 | 0.066840 | 0.250 | 1.000 | PASS |

## Resources and connected components

- Baseline RAG service CPU: 2.930000 s;
  sampled RAG RSS peak: 56803328 bytes.
- Indexed RAG service CPU: 0.020000 s;
  sampled RAG RSS peak: 55918592 bytes.
- Whole-test monitor: {'sample_count': 23, 'minimum_host_available_bytes': 4749041664, 'minimum_disk_free_bytes': 9719689216, 'peak_process_tree_rss_bytes': 320643072, 'process_tree_cpu_seconds': 3.12, 'sample_interval_seconds': 0.2, 'limits_are_sampled_not_hard_host_isolation': True, 'breach': None}.
- Framework / RAG / Recall / MathMesh / Stability revisions:
  `{"framework": "13b0ab7552d6999c314b592484cdcdf522fdb254", "mathmesh": "00833bf79f7ad48672b1494f9723b2bd112f26f7", "rag": "0483e0fcfcdd348a3102857a65e495b5b697d6e8", "recall": "8a6222426722a589e53643275e6b8df5f9ae61b2", "stability": "9e7a254ee9607b23ae35b756110d3713ad0dac45"}`.
- Stability ran as an advisory only; MathMesh accepted and verified the paired
  event receipts. Neither component's startup or audit latency is included in
  the retrieval timing boundary.

## Limits

This short sample measures the actual lexical/extractive path, not semantic
retrieval or model inference. It is not a 300K qualification. Host monitoring
is sampled and cooperative; the shared host had no swap and this test does not
claim hard host isolation. A result below 20× is a **FAIL** against the target,
not evidence that the full ecosystem reaches it.
