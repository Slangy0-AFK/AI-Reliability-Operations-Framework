"""Loopback-only service for the shared, pinned local SmolLM2 runtime."""

import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from adapters.zeta_pretrained_runner import (
    SMALL_MODEL_ID,
    SMALL_MODEL_REVISION,
    PretrainedZetaRunner,
)
from qualification.framework_memory_rag import FrameworkMemoryRag
from qualification.pretrained_memory_rag import PretrainedMemoryRag

MODEL_CONTEXT_TOKENS = 512
MODEL_NEW_TOKENS = 64


class GenerateRequest(BaseModel):
    query: str
    chunks: list[str]


@asynccontextmanager
async def lifespan(app: FastAPI):
    model_path = os.environ.get("FRAMEWORK_RAG_MODEL_DIRECTORY")
    memory_path = os.environ.get("FRAMEWORK_MEMORY_RAG_PATH")
    if not model_path or not memory_path:
        raise RuntimeError("local model and baseline memory paths are required")
    runner = PretrainedZetaRunner(Path(model_path), max_tokens=MODEL_CONTEXT_TOKENS)
    runner.initialize(
        model_id=SMALL_MODEL_ID,
        revision=SMALL_MODEL_REVISION,
        precision="float32",
    )
    memory = FrameworkMemoryRag(Path(memory_path))
    app.state.generator = PretrainedMemoryRag(
        memory,
        runner,
        max_new_tokens=MODEL_NEW_TOKENS,
        decode_mode="cached",
        answer_mode="question",
    )
    yield


app = FastAPI(title="Pinned Local LLM Inference", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, Any]:
    generator = getattr(app.state, "generator", None)
    if generator is None:
        return {"ready": False}
    provenance = generator.runner.provenance
    if not isinstance(provenance, dict):
        raise RuntimeError("local model provenance is unavailable")
    return {
        "ready": True,
        "model_id": provenance["model_id"],
        "model_revision": provenance["model_revision"],
        "tokenizer_revision": provenance["tokenizer_revision"],
        "zeta_revision": provenance["repository_commit"],
        "precision": provenance["precision"],
        "max_context_tokens": generator.runner.max_tokens,
        "max_new_tokens": generator.max_new_tokens,
        "decode_mode": generator.decode_mode,
    }


@app.post("/generate")
def generate(
    request: GenerateRequest,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    expected = os.environ.get("LLM_SERVICE_TOKEN", "")
    supplied = (
        authorization.removeprefix("Bearer ")
        if authorization and authorization.startswith("Bearer ")
        else ""
    )
    if not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="invalid model service credential")
    if (not request.query.strip() or len(request.query) > 1024
            or len(request.chunks) > 100
            or any(not isinstance(chunk, str) or len(chunk) > 16_384 for chunk in request.chunks)):
        raise HTTPException(status_code=422, detail="model request exceeds bounded input limits")
    answer, evidence = app.state.generator.generate_with_evidence(request.query, request.chunks)
    evidence = {
        **evidence,
        "max_context_tokens": app.state.generator.runner.max_tokens,
        "max_new_tokens": app.state.generator.max_new_tokens,
    }
    return {"answer": answer, "evidence": evidence}
