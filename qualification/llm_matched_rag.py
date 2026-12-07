"""Test-only matched RAG adapter using one shared local model service."""

import json
import os
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from qualification.framework_memory_rag import StructuredQualificationRag

MODEL_EVIDENCE_FIELDS = frozenset({
    "backend", "decode_mode", "model_id", "model_revision", "tokenizer_id",
    "tokenizer_revision", "zeta_revision", "precision", "input_tokens",
    "output_tokens", "model_execution_seconds",
})


class LocalModelClient:
    def __init__(self, base_url: str, token: str) -> None:
        if not base_url.startswith("http://127.0.0.1:") or not token:
            raise ValueError("the shared model service must use a loopback URL and token")
        self.base_url = base_url.rstrip("/")
        self.token = token

    def generate_with_evidence(self, query: str, chunks: list[str]) -> tuple[str, dict[str, Any]]:
        request = Request(
            self.base_url + "/generate",
            data=json.dumps({"query": query, "chunks": chunks}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=180) as response:
                body = json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            raise RuntimeError(f"shared local model service returned HTTP {error.code}") from None
        except (URLError, TimeoutError) as error:
            raise RuntimeError("shared local model service request failed") from error
        if (not isinstance(body, dict) or not isinstance(body.get("answer"), str)
                or not isinstance(body.get("evidence"), dict)
                or set(body["evidence"]) != MODEL_EVIDENCE_FIELDS):
            raise RuntimeError("shared local model service returned invalid generation evidence")
        return body["answer"], body["evidence"]


class LLMBackedQualificationRag:
    version = None

    def __init__(self, memory: StructuredQualificationRag, model: LocalModelClient) -> None:
        self.memory = memory
        self.model = model

    def retrieve(self, query: str) -> list[str]:
        return self.memory.retrieve(query)

    def generate(self, query: str, chunks: list[str]) -> str:
        answer, _ = self.model.generate_with_evidence(query, chunks)
        return answer

    def generate_with_evidence(self, query: str, chunks: list[str]) -> tuple[str, dict[str, Any]]:
        return self.model.generate_with_evidence(query, chunks)


def create_adapter() -> LLMBackedQualificationRag:
    if os.environ.get("FRAMEWORK_MEMORY_RAG_TEST_ONLY") != "1":
        raise RuntimeError("model-backed memory RAG requires explicit test-only opt-in")
    memory_path = os.environ.get("FRAMEWORK_MEMORY_RAG_PATH")
    mode = os.environ.get("FRAMEWORK_MEMORY_SEARCH_MODE")
    model_url = os.environ.get("LLM_SERVICE_URL")
    model_token = os.environ.get("LLM_SERVICE_TOKEN")
    if not memory_path or not model_url or not model_token:
        raise ValueError("memory and shared local model service settings are required")
    if mode not in {"baseline", "indexed"}:
        raise ValueError("search mode must be baseline or indexed")
    return LLMBackedQualificationRag(
        StructuredQualificationRag(Path(memory_path), mode=mode),
        LocalModelClient(model_url, model_token),
    )
