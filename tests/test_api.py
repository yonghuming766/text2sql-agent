from __future__ import annotations

import json
import unittest
from dataclasses import replace

from fastapi.testclient import TestClient

import support
from app.evaluation import sha256_file, write_report
from app.main import create_app
from app.seed import build_database


class APITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = support.temp_dir("api_")
        cls.tmp = support.Path(cls._tmp.name)
        cls.db_path = cls.tmp / "campus_store.db"
        build_database(cls.db_path)
        cls.before_hash = sha256_file(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self._case = support.temp_dir("case_")
        self.case_tmp = support.Path(self._case.name)
        self.settings = support.make_settings(
            self.case_tmp, self.db_path, evidence_dir=self.case_tmp / "evidence"
        )

    def tearDown(self):
        self._case.cleanup()

    def make_client(self, settings=None):
        app = create_app(settings or self.settings)
        client = TestClient(app)
        self.addCleanup(client.close)
        return client

    def test_home_serves_self_contained_offline_frontend(self):
        client = self.make_client()
        response = client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])
        html = response.text
        for marker in ["Campus Insight", 'id="questionInput"', "/static/app.js", "/static/styles.css", "非 LLM"]:
            self.assertIn(marker, html)
        js = client.get("/static/app.js")
        css = client.get("/static/styles.css")
        self.assertEqual(js.status_code, 200)
        self.assertEqual(css.status_code, 200)
        for asset in (html, js.text, css.text):
            lower = asset.lower()
            self.assertNotIn("http://", lower)
            self.assertNotIn("https://", lower)
            self.assertNotIn("cdn.", lower)
            self.assertNotIn("unpkg", lower)
            self.assertNotIn("googleapis", lower)
        self.assertEqual(client.get("/docs").status_code, 404)
        self.assertEqual(client.get("/redoc").status_code, 404)
        schema = client.get("/openapi.json")
        self.assertEqual(schema.status_code, 200)
        self.assertTrue({"/ask", "/health", "/history", "/eval"}.issubset(schema.json()["paths"]))

    def test_health_reports_offline_default_and_unconfigured_llm(self):
        client = self.make_client()
        response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["service"], "text2sql-agent")
        self.assertTrue(data["db"]["exists"])
        self.assertEqual(data["db"]["table_counts"]["orders"], 1500)
        self.assertTrue(data["db"]["read_only_probe"])
        providers = data["providers"]
        self.assertEqual(providers["default"], "offline_rules")
        self.assertFalse(providers["offline_rules"]["is_llm"])
        self.assertTrue(providers["offline_rules"]["available"])
        self.assertEqual(providers["offline_rules"]["kind"], "offline_rule_based")
        self.assertGreaterEqual(providers["offline_rules"]["template_count"], 60)
        self.assertTrue(providers["openai_compatible"]["is_llm"])
        self.assertFalse(providers["openai_compatible"]["available"])
        self.assertEqual(
            providers["openai_compatible"]["missing_env"],
            ["T2S_LLM_BASE_URL", "T2S_LLM_API_KEY", "T2S_LLM_MODEL"],
        )
        self.assertIsNone(providers["openai_compatible"]["model"])
        self.assertEqual(data["limits"]["max_retries"], 2)
        self.assertEqual(data["benchmark"]["question_count"], 72)
        self.assertFalse(data["evidence"]["eval_report_available"])
        self.assertNotIn("sk-", json.dumps(data).lower())
        self.assertNotIn('"api_key":', json.dumps(data).lower())

    def test_ask_success_shape_provider_marking_and_result(self):
        client = self.make_client()
        response = client.post(
            "/ask",
            json={"question": "按门店统计2025年11月的销售额，从高到低排列。", "provider": "auto"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "ok")
        self.assertTrue(data["ok"])
        self.assertEqual(data["provider"]["id"], "offline_rules")
        self.assertEqual(data["provider"]["kind"], "offline_rule_based")
        self.assertFalse(data["provider"]["is_llm"])
        self.assertEqual(data["attempts"], 1)
        self.assertEqual(data["max_retries"], 2)
        self.assertIsNone(data["error"])
        self.assertIn("SUM", data["sql"])
        self.assertEqual(len(data["result"]["columns"]), 2)
        self.assertEqual(data["result"]["row_count"], 5)
        self.assertFalse(data["result"]["truncated"])
        self.assertIn("查询成功", data["summary"])
        self.assertTrue(data["explanation"])
        self.assertGreaterEqual(data["elapsed_ms"], 0.0)
        self.assertIsInstance(data["history_id"], int)
        self.assertEqual(len(data["trace"]), 1)
        trace = data["trace"][0]
        for key in ("attempt", "sql", "status", "latency_ms", "error", "provider", "template"):
            self.assertIn(key, trace)
        self.assertEqual(trace["status"], "ok")
        self.assertIsNone(trace["error"])
        # The first row is the highest-selling store (descending order).
        self.assertGreaterEqual(data["result"]["rows"][0][1], data["result"]["rows"][-1][1])

    def test_ask_unsupported_question_fails_honestly_with_trace(self):
        client = self.make_client()
        response = client.post(
            "/ask",
            json={"question": "帮我预测一下下个季度的股市行情。", "provider": "offline_rules"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "invalid_generation")
        self.assertFalse(data["ok"])
        self.assertEqual(data["attempts"], 3)
        self.assertIsNone(data["result"])
        self.assertIsInstance(data["history_id"], int)
        self.assertIn("未覆盖", data["error"])
        self.assertIn("不是 LLM", data["error"])
        self.assertEqual(len(data["trace"]), 3)
        self.assertEqual({entry["status"] for entry in data["trace"]}, {"invalid_generation"})
        self.assertIn("共尝试 3 次", data["summary"])

    def test_ask_validation_errors_and_provider_unavailable(self):
        client = self.make_client()
        for question in ["", "   \n"]:
            response = client.post("/ask", json={"question": question})
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["detail"]["code"], "invalid_question")
        response = client.post("/ask", json={"question": "问" * 501})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "invalid_question")
        response = client.post("/ask", json={"question": "测试", "provider": "unknown-provider"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"]["code"], "invalid_provider")
        response = client.post(
            "/ask", json={"question": "测试", "provider": "openai_compatible"}
        )
        self.assertEqual(response.status_code, 503)
        detail = response.json()["detail"]
        self.assertEqual(detail["code"], "provider_unavailable")
        self.assertEqual(
            detail["missing_env"],
            ["T2S_LLM_BASE_URL", "T2S_LLM_API_KEY", "T2S_LLM_MODEL"],
        )
        self.assertNotIn("result", response.json())

    def test_history_persists_history_id_across_requests_and_app_restart(self):
        client = self.make_client()
        question = "2025年12月共有多少笔订单？"
        ask = client.post("/ask", json={"question": question, "provider": "offline_rules"})
        self.assertEqual(ask.status_code, 200)
        ask_data = ask.json()
        self.assertIsInstance(ask_data["history_id"], int)
        response = client.get("/history?limit=5")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertGreaterEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["id"], ask_data["history_id"])
        self.assertEqual(data["items"][0]["question"], question)
        self.assertEqual(data["items"][0]["status"], "ok")
        self.assertEqual(data["items"][0]["provider"]["kind"], "offline_rule_based")
        self.assertIn("trace", data["items"][0])
        self.assertIn("result", data["items"][0])

        restarted = self.make_client(replace(self.settings))
        again = restarted.get("/history?limit=5").json()
        self.assertEqual(again["total"], data["total"])
        self.assertEqual(again["items"][0]["id"], ask_data["history_id"])
        for bad_limit in (0, 101):
            self.assertEqual(client.get(f"/history?limit={bad_limit}").status_code, 422)

    def test_eval_get_before_archive_and_post_run_does_not_overwrite_archive(self):
        client = self.make_client()
        before = client.get("/eval")
        self.assertEqual(before.status_code, 200)
        self.assertFalse(before.json()["available"])
        self.assertIsNone(before.json()["report"])
        run = client.post("/eval", json={"provider": "offline_rules", "repetitions": 1})
        self.assertEqual(run.status_code, 200)
        data = run.json()
        self.assertTrue(data["available"])
        self.assertFalse(data["persisted"])
        self.assertIsNone(data["report_path"])
        report = data["report"]
        self.assertEqual(report["benchmark"]["question_count"], 72)
        self.assertEqual(report["methods"]["agent_loop"]["metrics"]["execution_accuracy_pct"], 100.0)
        self.assertEqual(report["safety"]["dangerous_cases_blocked"], 20)
        self.assertFalse(report["provider"]["is_llm"])
        after_run = client.get("/eval").json()
        self.assertFalse(after_run["available"], "POST must not silently write the archive")
        write_report(report, self.settings.evidence_dir)
        archived = client.get("/eval")
        self.assertEqual(archived.status_code, 200)
        archived_data = archived.json()
        self.assertTrue(archived_data["available"])
        self.assertEqual(archived_data["report"], report)
        self.assertTrue(archived_data["report_path"].endswith("evidence/eval_report.json"))

    def test_eval_request_validation_and_provider_unavailable(self):
        client = self.make_client()
        self.assertEqual(
            client.post("/eval", json={"provider": "offline_rules", "repetitions": 0}).status_code,
            422,
        )
        self.assertEqual(
            client.post("/eval", json={"provider": "offline_rules", "repetitions": 11}).status_code,
            422,
        )
        response = client.post("/eval", json={"provider": "openai_compatible"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"]["code"], "provider_unavailable")

    def test_ask_does_not_modify_business_database(self):
        client = self.make_client()
        response = client.post("/ask", json={"question": "金卡会员一共有多少人？"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["rows"], [[10]])
        self.assertEqual(sha256_file(self.db_path), self.before_hash)

    def test_configured_llm_is_reported_by_health_without_leaking_key(self):
        fake_key = "sk-test-fake-key-NOT-REAL-should-not-leak"
        settings = replace(
            self.settings,
            openai_base_url="https://llm.example.test/v1",
            openai_api_key=fake_key,
            openai_model="demo-model",
        )
        client = self.make_client(settings)
        response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        providers = data["providers"]
        self.assertEqual(providers["default"], "openai_compatible")
        self.assertTrue(providers["openai_compatible"]["available"])
        self.assertEqual(providers["openai_compatible"]["missing_env"], [])
        self.assertEqual(providers["openai_compatible"]["model"], "demo-model")
        self.assertNotIn(fake_key, response.text)
        self.assertNotIn("api_key", response.text.lower())
        # Explicit offline remains available and does not need the network.
        offline = client.post(
            "/ask", json={"question": "金卡会员一共有多少人？", "provider": "offline_rules"}
        )
        self.assertEqual(offline.status_code, 200)
        self.assertFalse(offline.json()["provider"]["is_llm"])
        self.assertEqual(sha256_file(self.db_path), self.before_hash)

    def test_history_db_and_business_db_must_not_be_the_same_file(self):
        settings = replace(self.settings, history_db_path=self.db_path)
        with self.assertRaises(ValueError):
            create_app(settings)

    def test_database_hash_is_unchanged_after_all_api_tests(self):
        self.assertEqual(sha256_file(self.db_path), self.before_hash)


if __name__ == "__main__":
    unittest.main()
