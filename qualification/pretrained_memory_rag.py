"""Test-only framework-memory backend with local pretrained Zeta generation."""

import os
import time
from pathlib import Path
from threading import Lock
from typing import Any

from qualification.framework_memory_rag import FrameworkMemoryHybridRag, FrameworkMemoryRag, FrameworkMemorySearchRag


class PretrainedMemoryRag:
    version = None

    def __init__(self, memory: FrameworkMemoryRag | FrameworkMemorySearchRag, runner: Any, *,
                 max_new_tokens: int = 16, decode_mode: str = "cached",
                 answer_mode: str = "repeat") -> None:
        if isinstance(max_new_tokens, bool) or not isinstance(max_new_tokens, int) or not 1 <= max_new_tokens <= 256:
            raise ValueError("max_new_tokens must be between 1 and 256")
        if decode_mode not in {"cached", "replay", "replay-equivalent"}:
            raise ValueError("decode_mode must be cached, replay, or replay-equivalent")
        if answer_mode not in {"repeat", "question"}:
            raise ValueError("answer_mode must be repeat or question")
        self.memory, self.runner, self.max_new_tokens = memory, runner, max_new_tokens
        self.decode_mode = decode_mode
        self.answer_mode = answer_mode
        self._lock = Lock()

    def retrieve(self, query: str) -> list[str]:
        return self.memory.retrieve(query)

    def generate(self, query: str, chunks: list[str]) -> str:
        with self._lock:
            answer, _ = self._generate(query, chunks, include_evidence=False)
            return answer

    def generate_with_evidence(self, query: str, chunks: list[str]) -> tuple[str, dict[str, Any]]:
        with self._lock:
            answer, evidence = self._generate(query, chunks, include_evidence=True)
            if evidence is None:
                raise RuntimeError("model execution evidence is unavailable")
            return answer, evidence

    def _generate(
        self, query: str, chunks: list[str], *, include_evidence: bool,
    ) -> tuple[str, dict[str, Any] | None]:
        provenance = getattr(self.runner, "provenance", None)
        provenance_fields = ("model_id", "model_revision", "tokenizer_id", "tokenizer_revision",
                             "repository_commit", "precision")
        if include_evidence and (
            not isinstance(provenance, dict)
            or any(not isinstance(provenance.get(field), str) or not provenance[field]
                   for field in provenance_fields)
        ):
            raise RuntimeError("initialized model provenance is required for execution evidence")
        if self.answer_mode == "repeat" and len(chunks) != 1:
            raise ValueError("exactly one stored fact is required")
        if not isinstance(query, str) or not query.strip() or any(not isinstance(chunk, str) for chunk in chunks):
            raise ValueError("query and retrieved sources must be strings")
        tokenizer = self.runner.tokenizer
        if tokenizer is None:
            raise RuntimeError("model tokenizer is not initialized")
        if self.answer_mode == "repeat":
            prompt = f"Repeat this sentence exactly, without adding anything:\n{chunks[0]}"
        else:
            sources = "\n".join(chunks)
            prompt = (
                "Answer the question in a complete sentence using only these sources. "
                "If the answer is not provided, say: I cannot answer from the supplied sources.\n"
                f"Sources:\n{sources}\nQuestion: {query}"
            )
        if len(prompt) > self.runner.max_tokens * 32:
            raise ValueError("stored fact exceeds bounded tokenizer input size")
        tokens = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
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
        started = time.monotonic()
        output = decode(
            tokens, max_new_tokens=self.max_new_tokens, eos_token_id=tokenizer.eos_token_id
        )
        elapsed = time.monotonic() - started
        generated = output["token_ids"]
        if not generated:
            raise ValueError("model produced no answer tokens")
        answer = tokenizer.decode(generated, skip_special_tokens=True).strip()
        if not answer:
            raise ValueError("model produced an empty answer")
        evidence = None
        if include_evidence:
            evidence = {
                "backend": "zeta-pretrained", "decode_mode": self.decode_mode,
                "model_id": provenance["model_id"], "model_revision": provenance["model_revision"],
                "tokenizer_id": provenance["tokenizer_id"], "tokenizer_revision": provenance["tokenizer_revision"],
                "zeta_revision": provenance["repository_commit"], "precision": provenance["precision"],
                "input_tokens": len(tokens), "output_tokens": len(generated),
                "model_execution_seconds": elapsed,
            }
        return answer, evidence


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
    retrieval_mode = os.environ.get("FRAMEWORK_RAG_RETRIEVAL_MODE", "exact-key")
    if retrieval_mode not in {"exact-key", "lexical", "hybrid"}:
        raise ValueError("FRAMEWORK_RAG_RETRIEVAL_MODE must be exact-key, lexical, or hybrid")
    model_size = os.environ.get("FRAMEWORK_RAG_MODEL_SIZE", "360m")
    if model_size not in {"135m", "360m"}:
        raise ValueError("FRAMEWORK_RAG_MODEL_SIZE must be 135m or 360m")
    def limit(name: str, default: int, maximum: int) -> int:
        raw = os.environ.get(name, str(default))
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
            raise ValueError(f"{name} must be a positive integer no greater than {maximum}")
        value = int(raw)
        if not 1 <= value <= maximum:
            raise ValueError(f"{name} must be a positive integer no greater than {maximum}")
        return value

    max_tokens = limit("FRAMEWORK_RAG_MAX_TOKENS", 128, 8192)
    max_new_tokens = limit("FRAMEWORK_RAG_MAX_NEW_TOKENS", 16, 256)
    max_request_bytes = limit("FRAMEWORK_RAG_MAX_REQUEST_BYTES", 512 * 1024 * 1024, 512 * 1024 * 1024)
    max_attention_work = limit("FRAMEWORK_RAG_MAX_ATTENTION_WORK", 1_000_000_000, 1_000_000_000)
    if max_new_tokens >= max_tokens:
        raise ValueError("FRAMEWORK_RAG_MAX_NEW_TOKENS must be less than FRAMEWORK_RAG_MAX_TOKENS")
    from adapters.zeta_pretrained_runner import (
        MODEL_ID, MODEL_REVISION, SMALL_MODEL_ID, SMALL_MODEL_REVISION, PretrainedZetaRunner,
    )

    memory_classes = {
        "exact-key": FrameworkMemoryRag, "lexical": FrameworkMemorySearchRag,
        "hybrid": FrameworkMemoryHybridRag,
    }
    memory = memory_classes[retrieval_mode](Path(memory_path))
    runner = PretrainedZetaRunner(Path(model_path), max_tokens=max_tokens,
                                  max_request_bytes=max_request_bytes, max_attention_work=max_attention_work)
    model_id, revision = ((SMALL_MODEL_ID, SMALL_MODEL_REVISION) if model_size == "135m"
                          else (MODEL_ID, MODEL_REVISION))
    runner.initialize(model_id=model_id, revision=revision, precision="float32")
    return PretrainedMemoryRag(memory, runner, max_new_tokens=max_new_tokens, decode_mode=decode_mode,
                               answer_mode="repeat" if retrieval_mode == "exact-key" else "question")
