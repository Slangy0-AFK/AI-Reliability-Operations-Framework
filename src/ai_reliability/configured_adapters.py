"""Adapters for the six-repository runtime."""
from __future__ import annotations

import importlib
import os
from collections.abc import Mapping
from typing import Any, Callable

from .adapters import CallableAdapter, JsonHttpAdapter


class RequestEnvelopeAdapter:
    """Translate the coordinator envelope into a service request contract."""

    def __init__(self, adapter: Any, module: str) -> None:
        self.adapter = adapter
        self.module = module

    def execute(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        request = dict(payload.get("request") or {})
        context = dict(payload.get("context") or {})
        trace_id = str(payload.get("trace_id") or "")
        service_payload = {
            "trace_id": trace_id,
            "module": self.module,
            "input": request,
            "context": context,
        }
        response = self.adapter.execute(service_payload)
        if not isinstance(response, Mapping):
            raise TypeError(f"{self.module} service must return a JSON object")
        return dict(response)


class ImportedFunctionAdapter(CallableAdapter):
    """Load a configured Python function using 'package.module:function' syntax."""

    def __init__(self, target: str) -> None:
        if ":" not in target:
            raise ValueError("Python adapter target must use package.module:function")
        module_name, function_name = target.split(":", 1)
        if not module_name or not function_name:
            raise ValueError("Python adapter target must use package.module:function")
        function = getattr(importlib.import_module(module_name), function_name)
        super().__init__(function)


def _http_module(module: str, endpoint_env: str, token_env: str) -> RequestEnvelopeAdapter:
    endpoint = os.environ.get(endpoint_env)
    if not endpoint:
        raise ValueError(f"{endpoint_env} is required to connect {module}")
    return RequestEnvelopeAdapter(
        JsonHttpAdapter(endpoint, token_env=token_env),
        module,
    )


def build_configured_adapters() -> dict[str, Any]:
    """Build adapters from deployment settings for the five specialist repos.

    MathMesh, Recall, and Deterministic RAG use their deployed JSON APIs.
    Zeta and System Stability load public Python functions from installed
    packages or source checkouts. No credentials or endpoints are embedded.
    """
    return {
        "mathmesh": _http_module("mathmesh", "MATHMESH_URL", "MATHMESH_TOKEN"),
        "recall": _http_module("recall", "RECALL_URL", "RECALL_TOKEN"),
        "deterministic-rag": _http_module(
            "deterministic-rag",
            "DETERMINISTIC_RAG_URL",
            "DETERMINISTIC_RAG_TOKEN",
        ),
        "zeta": ImportedFunctionAdapter(_required("ZETA_FUNCTION")),
        "system-stability": ImportedFunctionAdapter(_required("SYSTEM_STABILITY_FUNCTION")),
    }


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"{name} is required to connect the configured Python module")
    return value
