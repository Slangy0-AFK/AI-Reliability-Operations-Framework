"""AI Reliability & Operations Framework public package API."""

from .adapters import CallableAdapter, JsonHttpAdapter, http_adapter_from_environment
from .bootstrap import DEFAULT_PIPELINE, build_system_runtime
from .integrations import IntegrationRegistry, IntegrationResult, ModuleRegistration
from .system import SystemResult, SystemRuntime

__version__ = "0.2.0"

__all__ = [
    "CallableAdapter",
    "DEFAULT_PIPELINE",
    "build_system_runtime",
    "IntegrationRegistry",
    "IntegrationResult",
    "JsonHttpAdapter",
    "ModuleRegistration",
    "SystemResult",
    "SystemRuntime",
    "http_adapter_from_environment",
]
