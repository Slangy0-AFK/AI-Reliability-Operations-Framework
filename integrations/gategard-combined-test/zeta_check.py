"""ContextWindow (zeta-scaling-toolkit) real-code check, run under the venv python.
Exercises the toolkit's own bounded cache claim: |R_t| <= S + W."""
import json, sys
sys.path.insert(0, sys.argv[1])
import torch
from zeta_scaling_toolkit.positions import StreamingKVCache
from zeta_scaling_toolkit.core import calibrate_gain

S, W, N = 4, 8, 20
cache = StreamingKVCache(window=W, sink_tokens=S)
for i in range(N):
    cache.append(torch.randn(1, 2), torch.randn(1, 2))
retained = int(cache.keys.shape[0])
cache_ok = retained <= S + W

stack = torch.nn.Sequential(torch.nn.Linear(8, 8), torch.nn.Tanh(), torch.nn.Linear(8, 8))
calibrate_gain(stack, torch.randn(4, 8), iters=3)
print(json.dumps({"retained": retained, "bound": S + W, "cache_bound_ok": cache_ok,
                  "calibrate_gain_ok": True}))
