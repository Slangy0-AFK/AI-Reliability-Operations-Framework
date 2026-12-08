"""Start the configured six-repository runtime.

Set the environment values in integrations/.env.example before creating
adapters. This module deliberately does not start network calls at import time.
"""
from __future__ import annotations

from .bootstrap import build_system_runtime
from .configured_adapters import build_configured_adapters


def create_runtime():
    """Create the coordinator with all five real adapters configured."""
    return build_system_runtime(build_configured_adapters())
