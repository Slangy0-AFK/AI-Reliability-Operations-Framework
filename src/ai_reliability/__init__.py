"""AI Reliability & Operations Framework public package API."""

from .adapters import CallableAdapter, JsonHttpAdapter, http_adapter_from_environment
from .integrations import IntegrationRegistry, IntegrationResult, ModuleRegistration

__version__ = "0.2.0"

__all__ = [
    "CallableAdapter",
    "IntegrationRegistry",
    "IntegrationResult",
    "JsonHttpAdapter",
    "ModuleRegistration",
    "http_adapter_from_environment",
]
