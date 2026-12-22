from __future__ import annotations

import json
import unittest
from dataclasses import replace

import httpx

import support
from app.errors import ProviderError
from app.providers.openai_compat import OpenAICompatibleProvider


class OpenAICompatibleProviderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = support.temp_dir("openai_")
        self.tmp = support.Path(self._tmp.name)
        self.settings = replace(
            support.make_settings(self.tmp),
            openai_base_url="https://llm.example.test/v1",
            openai_api_key="sk-test-secret-not-a-real-key",
            openai_model="demo-model",
            openai_timeout_seconds=3.0,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _provider(self, handler) -> tuple[OpenAICompatibleProvider, list[httpx.Request]]:
        seen: list[httpx.Request] = []

        def wrapped(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

        return OpenAICompatibleProvider(self.settings, transport=httpx.MockTransport(wrapped)), seen

    @staticmethod
    def _completion(content: str) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": content}}
                ],
            },
        )

    def test_request_contract_auth_header_schema_and_fenced_sql_extraction(self):
        provider, seen = self._provider(
            lambda request: self._completion("```sql\nSELECT COUNT(*) AS order_count FROM orders\n```")
        )
        question = "2025年12月共有多少笔订单？"
        generation = provider.generate(question)
        self.assertEqual(generation.sql, "SELECT COUNT(*) AS order_count FROM orders")
        self.assertEqual(generation.template, "llm_chat_completion")
        self.assertIn("SELECT COUNT(*)", generation.raw)
        self.assertEqual(len(seen), 1)
        request = seen[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(str(request.url), "https://llm.example.test/v1/chat/completions")
        self.assertEqual(
            request.headers["authorization"], "Bearer sk-test-secret-not-a-real-key"
        )
        payload = json.loads(request.content)
        self.assertEqual(payload["model"], "demo-model")
        self.assertEqual(payload["temperature"], 0)
        self.assertEqual([m["role"] for m in payload["messages"]], ["system", "user"])
        system = payload["messages"][0]["content"]
        user = payload["messages"][1]["content"]
        self.assertIn("SQLite", system)
        for table in ["stores", "orders", "order_items", "inventory", "members"]:
            self.assertIn(table, system)
        self.assertIn(question, user)
        self.assertNotIn("sk-test-secret", json.dumps(provider.public_info()))

    def test_feedback_is_included_in_retry_prompt(self):
        provider, seen = self._provider(
            lambda request: self._completion("SELECT COUNT(*) AS n FROM orders")
        )
        feedback = (
            "上一次生成的 SQL：\nSELECT missing_column FROM orders\n"
            "失败状态：execution_error\n错误信息：[execution_error] SQL 执行失败：no such column: missing_column"
        )
        provider.generate("2025年12月共有多少笔订单？", feedback=feedback)
        user = json.loads(seen[0].content)["messages"][1]["content"]
        self.assertIn("上一次尝试失败", user)
        self.assertIn("missing_column", user)
        self.assertIn("execution_error", user)
        self.assertIn("2025年12月共有多少笔订单", user)

    def test_plain_content_and_base_url_already_ending_in_chat_completions(self):
        settings = replace(self.settings, openai_base_url="https://llm.example.test/v1/chat/completions/")
        provider = OpenAICompatibleProvider(
            settings,
            transport=httpx.MockTransport(
                lambda request: self._completion("SELECT 1 AS ok")
            ),
        )
        self.assertEqual(provider.endpoint, "https://llm.example.test/v1/chat/completions")
        generation = provider.generate("test")
        self.assertEqual(generation.sql, "SELECT 1 AS ok")

    def test_http_error_becomes_provider_error_without_leaking_key(self):
        provider, _ = self._provider(
            lambda request: httpx.Response(
                429, json={"error": {"message": "rate limited for demo"}}
            )
        )
        with self.assertRaises(ProviderError) as ctx:
            provider.generate("test")
        message = str(ctx.exception)
        self.assertIn("HTTP 429", message)
        self.assertEqual(ctx.exception.code, "provider_error")
        self.assertNotIn("sk-test-secret", message)

    def test_network_exception_becomes_provider_error(self):
        def fail(request):
            raise httpx.ConnectError("connection refused", request=request)

        provider, _ = self._provider(fail)
        with self.assertRaises(ProviderError) as ctx:
            provider.generate("test")
        self.assertIn("LLM 网络请求失败", str(ctx.exception))
        self.assertNotIn("sk-test-secret", str(ctx.exception))

    def test_malformed_responses_become_provider_error(self):
        responses = [
            lambda request: httpx.Response(200, text="<html>not json</html>"),
            lambda request: httpx.Response(200, json={"choices": []}),
            lambda request: httpx.Response(200, json={"choices": [{"message": {"content": ""}}]}),
            lambda request: httpx.Response(200, json={"choices": [{"message": {"content": None}}]}),
        ]
        for handler in responses:
            with self.subTest(handler=handler):
                provider, _ = self._provider(handler)
                with self.assertRaises(ProviderError):
                    provider.generate("test")

    def test_provider_declares_llm_kind_and_requires_settings(self):
        provider = OpenAICompatibleProvider(self.settings, transport=httpx.MockTransport(lambda r: httpx.Response(500)))
        info = provider.public_info()
        self.assertTrue(info["is_llm"])
        self.assertEqual(info["kind"], "openai_compatible_llm")
        self.assertEqual(info["model"], "demo-model")
        bad = replace(self.settings, openai_api_key="")
        with self.assertRaises(ValueError) as ctx:
            OpenAICompatibleProvider(bad)
        self.assertIn("T2S_LLM_API_KEY", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
