"""Configuration with safe, local defaults."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    database: str = ":memory:"
    max_retries: int = 2
    event_limit: int = 1000

    def __post_init__(self) -> None:
        if not self.database:
            raise ValueError("database must not be empty")
        if not 0 <= self.max_retries <= 10:
            raise ValueError("max_retries must be between 0 and 10")
        if self.event_limit < 1:
            raise ValueError("event_limit must be positive")
