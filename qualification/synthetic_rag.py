"""Local synthetic corpus and extractive generator for isolated RAG testing."""

import hashlib
import re

DOCUMENTS = (
    "The synthetic control plane records every request in a hash chained audit log.",
    "The synthetic storage system restores checkpoints after a controlled interruption.",
)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


class SyntheticExtractiveRag:
    """A real lexical retriever and extractive answer, not a language model."""

    version = hashlib.sha256("\n".join(DOCUMENTS).encode()).hexdigest()

    def retrieve(self, query: str) -> list[str]:
        terms = _words(query)
        scored = [(len(terms & _words(document)), document) for document in DOCUMENTS]
        return [document for score, document in sorted(scored, reverse=True) if score > 0]

    def generate(self, query: str, chunks: list[str]) -> str:
        if not chunks:
            raise ValueError("no synthetic source matches the query")
        return chunks[0]


def create_adapter() -> SyntheticExtractiveRag:
    return SyntheticExtractiveRag()
