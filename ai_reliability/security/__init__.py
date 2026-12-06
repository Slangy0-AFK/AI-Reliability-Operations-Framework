"""Trust classification and fail-closed permission enforcement."""

from .policy import PolicyEngine, classify_input

__all__ = ["PolicyEngine", "classify_input"]
