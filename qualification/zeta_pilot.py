#!/usr/bin/env python3
"""Run a small synthetic-weight Zeta/Recall inference and checkpoint pilot."""

import json
import tempfile
from pathlib import Path

import torch

from adapters.smollm2_architecture import SmolLM2ModelShell
from adapters.zeta_adapter import ZetaToolkitAdapter
from adapters.zeta_native_runner import NativeZetaRunner, checkpoint_revision
import zeta_scaling_toolkit


def main():
    torch.set_num_threads(1)
    with tempfile.TemporaryDirectory(prefix="zeta-pilot-") as directory:
        root = Path(directory)
        config = {
            "vocab_size": 256, "hidden_size": 16, "num_hidden_layers": 2,
            "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 4,
            "intermediate_size": 32, "max_position_embeddings": 32,
        }
        torch.manual_seed(7)
        model = SmolLM2ModelShell(**config)
        (root / "config.json").write_text(json.dumps(config))
        torch.save(model.state_dict(), root / "model.pt")
        runner = NativeZetaRunner()
        runner.initialize(model_id=str(root), revision=checkpoint_revision(root), precision="float32")
        zeta_root = Path(zeta_scaling_toolkit.__file__).resolve().parent.parent
        adapter = ZetaToolkitAdapter(zeta_root, zeta_scaling_toolkit.__version__, runner=runner)
        first = adapter.execute("model_inference", {"input_tokens": runner.tokenize("zeta")})
        runner.save_checkpoint(root / "resume.json")
        resumed = runner.resume(root / "resume.json", runner.tokenize("!"))
        print(json.dumps({"first": first, "resumed": resumed,
                          "kind": "synthetic untrained local model, not pretrained"}, indent=2))


if __name__ == "__main__":
    main()
