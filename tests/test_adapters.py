import json
import os
import unittest
from unittest.mock import patch

from ai_reliability.adapters import CallableAdapter, JsonHttpAdapter, http_adapter_from_environment


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class AdapterTests(unittest.TestCase):
    def test_callable_adapter(self):
        adapter = CallableAdapter(lambda payload: {"value": payload["value"] + 1})
        self.assertEqual(adapter.execute({"value": 2}), {"value": 3})

    def test_callable_adapter_requires_mapping(self):
        adapter = CallableAdapter(lambda payload: "invalid")
        with self.assertRaises(TypeError):
            adapter.execute({})

    def test_http_adapter_posts_json_and_returns_object(self):
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["method"] = request.method
            captured["body"] = json.loads(request.data.decode("utf-8"))
            captured["timeout"] = timeout
            return FakeResponse(b'{"accepted": true}')

        adapter = JsonHttpAdapter("https://service.example/api", timeout=4, opener=opener)
        self.assertEqual(adapter.execute({"task": "check"}), {"accepted": True})
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["body"], {"task": "check"})
        self.assertEqual(captured["timeout"], 4)

    def test_http_adapter_rejects_insecure_remote_endpoint(self):
        with self.assertRaises(ValueError):
            JsonHttpAdapter("http://service.example/api")

    def test_http_adapter_allows_local_development_endpoint(self):
        adapter = JsonHttpAdapter("http://127.0.0.1:8080/api", opener=lambda *a, **k: FakeResponse(b'{}'))
        self.assertEqual(adapter.execute({}), {})

    def test_environment_factory_requires_endpoint(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                http_adapter_from_environment("MISSING_SERVICE_URL")

    def test_environment_factory_reads_endpoint(self):
        with patch.dict(os.environ, {"TEST_SERVICE_URL": "https://service.example/api"}):
            adapter = http_adapter_from_environment("TEST_SERVICE_URL")
        self.assertEqual(adapter.endpoint, "https://service.example/api")


if __name__ == "__main__":
    unittest.main()
