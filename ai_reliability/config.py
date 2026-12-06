"""Validated framework configuration."""

from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigurationError


@dataclass(frozen=True)
class FrameworkConfig:
    data_dir: Path = Path(".ai-reliability")
    retention_days: int | None = 90
    allowed_tools: frozenset[str] = frozenset()
    approval_required_tools: frozenset[str] = frozenset()
    redact_fields: frozenset[str] = frozenset({"password", "token", "secret", "authorization"})
    max_retries: int = 2
    circuit_failure_threshold: int = 3
    circuit_reset_seconds: float = 30.0
    extra: dict[str, str] = field(default_factory=dict)
    stability_toolkit_repo: Path | None = None

    def __post_init__(self) -> None:
        if self.retention_days is not None and self.retention_days < 0:
            raise ConfigurationError("retention_days must be non-negative or None")
        if self.max_retries < 0:
            raise ConfigurationError("max_retries must be non-negative")
        if self.circuit_failure_threshold < 1:
            raise ConfigurationError("circuit_failure_threshold must be positive")
        if self.circuit_reset_seconds < 0:
            raise ConfigurationError("circuit_reset_seconds must be non-negative")
