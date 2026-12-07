"""Test-only matched RAG adapter using the pinned local SmolLM2 model."""

import os
from pathlib import Path

from adapters.zeta_pretrained_runner import (
    SMALL_MODEL_ID,
    SMALL_MODEL_REVISION,
    PretrainedZetaRunner,
)
from qualification.framework_memory_rag import StructuredQualificationRag
from qualification.pretrained_memory_rag import PretrainedMemoryRag


def create_adapter() -> PretrainedMemoryRag:
    if os.environ.get("FRAMEWORK_MEMORY_RAG_TEST_ONLY") != "1":
        raise RuntimeError("model-backed memory RAG requires explicit test-only opt-in")
    memory_path = os.environ.get("FRAMEWORK_MEMORY_RAG_PATH")
    model_path = os.environ.get("FRAMEWORK_RAG_MODEL_DIRECTORY")
    mode = os.environ.get("FRAMEWORK_MEMORY_SEARCH_MODE")
    if not memory_path or not model_path:
        raise ValueError("memory and local model directories are required")
    if mode not in {"baseline", "indexed"}:
        raise ValueError("search mode must be baseline or indexed")

    memory = StructuredQualificationRag(Path(memory_path), mode=mode)
    runner = PretrainedZetaRunner(Path(model_path), max_tokens=128)
    runner.initialize(
        model_id=SMALL_MODEL_ID,
        revision=SMALL_MODEL_REVISION,
        precision="float32",
    )
    return PretrainedMemoryRag(
        memory,
        runner,
        max_new_tokens=32,
        decode_mode="cached",
        answer_mode="question",
    )
