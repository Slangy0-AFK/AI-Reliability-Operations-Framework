"""Test-only RAG backend for exact-key reads of framework memory."""

import os
import re
from datetime import datetime, timezone
from pathlib import Path

from ai_reliability.memory import MemoryStore

QUERY = re.compile(r"retrieve memory ([A-Za-z0-9._:-]+)\Z")
COMPARE_QUERY = re.compile(
    r"Compare memory current version ([1-9][0-9]{0,8}) with the latest version\. "
    r"The first source is older and the second is newer\. Return only the complete latest statement\.\Z"
)
WORDS = re.compile(r"[A-Za-z0-9]+")
STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does",
    "for", "from", "how", "in", "is", "it", "of", "on", "or", "that", "the",
    "this", "to", "was", "what", "when", "where", "which", "who", "with",
})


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


class FrameworkMemorySearchRag:
    """Test-only lexical retrieval over actual current framework memory."""

    version = None

    def __init__(self, path: Path) -> None:
        if not path.is_file():
            raise FileNotFoundError(f"Framework memory database not found: {path}")
        self.store = MemoryStore(path)
        self.store.enable_lexical_search()

    def retrieve(self, query: str) -> list[str]:
        if not isinstance(query, str) or not query.strip() or len(query) > 1024:
            raise ValueError("query must be a non-empty string of at most 1024 characters")
        words = WORDS.findall(query)
        if any(len(word) > 128 for word in words):
            raise ValueError("search terms must not exceed 128 characters")
        terms = list(dict.fromkeys(word.lower() for word in words if word.lower() not in STOP_WORDS))
        if not 1 <= len(terms) <= 16:
            raise ValueError("query must have 1 to 16 distinct searchable terms")
        return [record.value for record in self.store.search_lexical(terms, limit=4)]

    def generate(self, query: str, chunks: list[str]) -> str:
        if not chunks:
            raise ValueError("no matching framework memory")
        return " ".join(chunks)


class FrameworkMemoryHybridRag(FrameworkMemorySearchRag):
    """Use exact-key lookup for explicit memory commands, lexical search otherwise."""

    def retrieve(self, query: str) -> list[str]:
        if not isinstance(query, str) or not query.strip() or len(query) > 1024:
            raise ValueError("query must be a non-empty string of at most 1024 characters")
        comparison = COMPARE_QUERY.fullmatch(query)
        if comparison is not None:
            earlier = self.store.get_version("current", int(comparison.group(1)))
            latest = self.store.get("current")
            if (earlier is None or latest is None or earlier.version >= latest.version
                    or (earlier.expires_at is not None and earlier.expires_at <= datetime.now(timezone.utc))):
                raise ValueError("comparison requires an earlier and a current memory version")
            return [earlier.value, latest.value]
        match = QUERY.fullmatch(query)
        if match is None:
            return super().retrieve(query)
        record = self.store.get(match.group(1))
        return [] if record is None else [record.value]


def create_adapter() -> FrameworkMemoryRag:
    if os.environ.get("FRAMEWORK_MEMORY_RAG_TEST_ONLY") != "1":
        raise RuntimeError("Framework memory RAG requires explicit test-only opt-in")
    path = os.environ.get("FRAMEWORK_MEMORY_RAG_PATH")
    if not path:
        raise ValueError("FRAMEWORK_MEMORY_RAG_PATH is required")
    return FrameworkMemoryRag(Path(path))


def create_search_adapter() -> FrameworkMemorySearchRag:
    if os.environ.get("FRAMEWORK_MEMORY_RAG_TEST_ONLY") != "1":
        raise RuntimeError("Framework memory RAG requires explicit test-only opt-in")
    path = os.environ.get("FRAMEWORK_MEMORY_RAG_PATH")
    if not path:
        raise ValueError("FRAMEWORK_MEMORY_RAG_PATH is required")
    return FrameworkMemorySearchRag(Path(path))
