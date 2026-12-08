"""Reusable adapters for local Python modules and authenticated JSON services."""
from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class CallableAdapter:
    """Wrap an in-process function or method in the repository adapter contract."""

    def __init__(self, function: Callable[[Mapping[str, Any]], Mapping[str, Any]]) -> None:
        if not callable(function):
            raise TypeError("function must be callable")
        self.function = function

    def execute(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        result = self.function(payload)
        if not isinstance(result, Mapping):
            raise TypeError("callable adapter output must be a mapping")
        return dict(result)


class JsonHttpAdapter:
    """POST JSON to a configured HTTPS service and return its JSON object response."""

    def __init__(
        self,
        endpoint: str,
        *,
        token_env: str | None = None,
        timeout: float = 15.0,
        opener: Callable[..., Any] = urlopen,
    ) -> None:
        parsed = urlparse(endpoint)
        local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if parsed.scheme != "https" and not local_http:
            raise ValueError("service endpoint must use HTTPS")
        if not parsed.netloc:
            raise ValueError("service endpoint must include a host")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.endpoint = endpoint
        self.token_env = token_env
        self.timeout = timeout
        self.opener = opener

    def execute(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token_env:
            token = os.environ.get(self.token_env)
            if token:
                headers["Authorization"] = f"Bearer {token}"
        request = Request(
            self.endpoint,
            data=json.dumps(dict(payload)).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self.opener(request, timeout=self.timeout) as response:
                body = response.read()
        except HTTPError as exc:
            raise RuntimeError(f"service returned HTTP {exc.code}") from None
        except URLError:
            raise RuntimeError("service connection failed") from None
        try:
            result = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("service response must be valid UTF-8 JSON") from None
        if not isinstance(result, Mapping):
            raise TypeError("service response must be a JSON object")
        return dict(result)


def http_adapter_from_environment(
    endpoint_env: str,
    *,
    token_env: str | None = None,
    timeout: float = 15.0,
) -> JsonHttpAdapter:
    """Build an HTTP adapter from deployment environment configuration."""
    endpoint = os.environ.get(endpoint_env)
    if not endpoint:
        raise ValueError(f"required service setting {endpoint_env} is missing")
    return JsonHttpAdapter(endpoint, token_env=token_env, timeout=timeout)
