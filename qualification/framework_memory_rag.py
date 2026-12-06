"""Test-only RAG backend for exact-key reads of framework memory."""

import os
import re
from pathlib import Path

from ai_reliability.memory import MemoryStore

QUERY = re.compile(r"retrieve memory ([A-Za-z0-9._:-]+)\Z")


class FrameworkMemoryRag:
    # A static version would cause the governor to cache outdated/deleted values.
    version = None

    def __init__(self, path: Path) -> None:
        if not path.is_file():
            raise FileNotFoundError(f"Framework memory database not found: {path}")
        self.store = MemoryStore(path)

    def retrieve(self, query: str) -> list[str]:
        match = QUERY.fullmatch(query)
        if match is None:
            raise ValueError("expected 'retrieve memory <key>'")
        record = self.store.get(match.group(1))
        return [] if record is None else [record.value]

    def generate(self, query: str, chunks: list[str]) -> str:
        if len(chunks) != 1:
            raise ValueError("no matching framework memory")
        return chunks[0]


def create_adapter() -> FrameworkMemoryRag:
    if os.environ.get("FRAMEWORK_MEMORY_RAG_TEST_ONLY") != "1":
        raise RuntimeError("Framework memory RAG requires explicit test-only opt-in")
    path = os.environ.get("FRAMEWORK_MEMORY_RAG_PATH")
    if not path:
        raise ValueError("FRAMEWORK_MEMORY_RAG_PATH is required")
    return FrameworkMemoryRag(Path(path))
