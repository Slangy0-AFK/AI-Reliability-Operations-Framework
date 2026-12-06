"""Test-only framework-memory backend with local pretrained Zeta generation."""

import os
from pathlib import Path
from threading import Lock
from typing import Any

from qualification.framework_memory_rag import FrameworkMemoryRag


class PretrainedMemoryRag:
    version = None

    def __init__(self, memory: FrameworkMemoryRag, runner: Any, *, max_new_tokens: int = 16,
                 decode_mode: str = "cached") -> None:
        if isinstance(max_new_tokens, bool) or not isinstance(max_new_tokens, int) or not 1 <= max_new_tokens <= 16:
            raise ValueError("max_new_tokens must be between 1 and 16")
        if decode_mode not in {"cached", "replay", "replay-equivalent"}:
            raise ValueError("decode_mode must be cached, replay, or replay-equivalent")
        self.memory, self.runner, self.max_new_tokens = memory, runner, max_new_tokens
        self.decode_mode = decode_mode
        self._lock = Lock()

    def retrieve(self, query: str) -> list[str]:
        return self.memory.retrieve(query)

    def generate(self, query: str, chunks: list[str]) -> str:
        with self._lock:
            return self._generate(chunks)

    def _generate(self, chunks: list[str]) -> str:
        if len(chunks) != 1:
            raise ValueError("exactly one stored fact is required")
        tokenizer = self.runner.tokenizer
        if tokenizer is None:
            raise RuntimeError("model tokenizer is not initialized")
        tokens = tokenizer.apply_chat_template(
            [{"role": "user", "content": f"Repeat this sentence exactly, without adding anything:\n{chunks[0]}"}],
            tokenize=True, add_generation_prompt=True,
        )
        if len(tokens) + self.max_new_tokens > self.runner.max_tokens:
            raise ValueError("stored fact exceeds bounded model pilot context")
        if self.decode_mode == "cached":
            decode = self.runner.generate_tokens
        elif self.decode_mode == "replay":
            decode = self.runner.generate_tokens_replay
        else:
            decode = self.runner.generate_tokens_replay_equivalent
        output = decode(
            tokens, max_new_tokens=self.max_new_tokens, eos_token_id=tokenizer.eos_token_id
        )
        generated = output["token_ids"]
        if not generated:
            raise ValueError("model produced no answer tokens")
        answer = tokenizer.decode(generated, skip_special_tokens=True).strip()
        if not answer:
            raise ValueError("model produced an empty answer")
        return answer


def create_adapter() -> PretrainedMemoryRag:
    if os.environ.get("FRAMEWORK_MEMORY_RAG_TEST_ONLY") != "1":
        raise RuntimeError("pretrained memory RAG requires explicit test-only opt-in")
    memory_path = os.environ.get("FRAMEWORK_MEMORY_RAG_PATH")
    model_path = os.environ.get("FRAMEWORK_RAG_MODEL_DIRECTORY")
    if not memory_path or not model_path:
        raise ValueError("FRAMEWORK_MEMORY_RAG_PATH and FRAMEWORK_RAG_MODEL_DIRECTORY are required")
    decode_mode = os.environ.get("FRAMEWORK_RAG_DECODE_MODE", "cached")
    if decode_mode not in {"cached", "replay", "replay-equivalent"}:
        raise ValueError("decode_mode must be cached, replay, or replay-equivalent")
    from adapters.zeta_pretrained_runner import MODEL_ID, MODEL_REVISION, PretrainedZetaRunner

    memory = FrameworkMemoryRag(Path(memory_path))
    runner = PretrainedZetaRunner(Path(model_path), max_tokens=64)
    runner.initialize(model_id=MODEL_ID, revision=MODEL_REVISION, precision="float32")
    return PretrainedMemoryRag(memory, runner, decode_mode=decode_mode)
