# Zeta model runner

**Later update:** A separate pinned pretrained runner and a 6/7-token
independent-reference pilot are now available. See
[memory integration status](MEMORY_INTEGRATION_STATUS.md) for results and
remaining long-context limits. The report below describes the earlier
synthetic-only `NativeZetaRunner`.

Recall commit `3d805a00c5329452ee7e7cb561f51a403718864c` adds an opt-in
`NativeZetaRunner` for strictly validated local shell configuration and weights.
It uses UTF-8 bytes as tokens, Zeta grouped-query attention and streaming
cache primitives, contiguous positions, CPU timing, process peak RSS and
finite/full-prefix equivalence checks. It checks SHA-256 integrity of config
and weights, saves token checkpoints exclusively, verifies their integrity,
and resumes by recomputing the prefix. The hashes are not authentication.

The short pilot used a random, untrained, two-layer 16-hidden-dimension model
with maximum context 32 and 4/5 byte tokens. Incremental/full-prefix maximum
absolute errors were `2.980232238769531e-07` and `3.5762786865234375e-07`;
checkpoint/resume and corrupt-checkpoint checks passed. The retained pilot's
process lifetime peak RSS was 245524 KiB. PyTorch warned that NumPy was not
available in that pilot environment; the pilot completed without it.
Throughput measurements from this tiny
pilot are not a comparative model benchmark.

The runner does **not** load the pinned Hugging Face model/tokenizer, validate
pretrained model outputs, implement cache eviction, establish long-context
correctness, or automatically activate in Recall's full qualification. Its
measured inference duration excludes tokenization and full-prefix validation.
Real trained-checkpoint support and a separately verified reference remain
required. See the [pilot output](../../qualification/evidence/zeta-pilot.json)
and the run guide for reproduction.
