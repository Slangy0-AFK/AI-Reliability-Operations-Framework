"""AI Reliability & Operations Framework public package API."""

from .adapters import CallableAdapter, JsonHttpAdapter, http_adapter_from_environment
from .integrations import IntegrationRegistry, IntegrationResult, ModuleRegistration
from .system import SystemResult, SystemRuntime

__version__ = "0.2.0"

__all__ = [
    "CallableAdapter",
    "IntegrationRegistry",
    "IntegrationResult",
    "JsonHttpAdapter",
    "ModuleRegistration",
    "SystemResult",
    "SystemRuntime",
    "http_adapter_from_environment",
]
