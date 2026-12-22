from __future__ import annotations

import time
import unittest

import support
from app.agent import Text2SQLAgent
from app.errors import InvalidQuestionError, ProviderError
from app.evaluation import sha256_file
from app.executor import ReadOnlyExecutor
from app.providers.base import SQLGeneration
from app.providers.offline_rules import OfflineRuleProvider
from app.seed import build_database
from support import ScriptedProvider, scripted_sql


class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = support.temp_dir("agent_")
        cls.tmp = support.Path(cls._tmp.name)
        cls.db_path = cls.tmp / "campus_store.db"
        build_database(cls.db_path)
        cls.executor = ReadOnlyExecutor(cls.db_path, max_rows=200, timeout_ms=2000)
        cls.before_hash = sha256_file(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _agent(self, provider, **kwargs):
        executor = kwargs.pop("executor", self.executor)
        return Text2SQLAgent(provider, executor, **kwargs)

    def test_offline_normal_question_returns_complete_traceable_outcome(self):
        agent = self._agent(OfflineRuleProvider())
        outcome = agent.ask("金卡会员一共有多少人？")
        self.assertEqual(outcome.status, "ok")
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.attempts, 1)
        self.assertEqual(outcome.max_retries, 2)
        self.assertEqual(outcome.provider["id"], "offline_rules")
        self.assertEqual(outcome.provider["kind"], "offline_rule_based")
        self.assertFalse(outcome.provider["is_llm"])
        self.assertEqual(outcome.result["columns"], ["member_count"])
        self.assertEqual(outcome.result["rows"], [[10]])
        self.assertIsNone(outcome.error)
        self.assertIn("查询成功", outcome.summary)
        self.assertTrue(outcome.explanation)
        self.assertFalse(outcome.provider["is_llm"])
        self.assertEqual(len(outcome.trace), 1)
        trace = outcome.trace[0]
        for key in ("attempt", "sql", "status", "latency_ms", "error", "provider", "template"):
            self.assertIn(key, trace)
        self.assertEqual(trace["attempt"], 1)
        self.assertEqual(trace["status"], "ok")
        self.assertIsNone(trace["error"])
        self.assertGreaterEqual(trace["latency_ms"], 0.0)
        self.assertTrue(trace["sql"].lstrip().upper().startswith("SELECT"))
        self.assertGreaterEqual(outcome.elapsed_ms, 0.0)
        payload = outcome.to_dict()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["attempts"], 1)

    def test_retry_after_real_execution_error_uses_feedback_and_succeeds(self):
        provider = ScriptedProvider(
            [
                scripted_sql("SELECT missing_column FROM orders LIMIT 1"),
                scripted_sql("SELECT COUNT(*) AS order_count FROM orders", template="fixed_sql"),
            ]
        )
        outcome = self._agent(provider, max_retries=2).ask("2025年还有多少订单？")
        self.assertEqual(outcome.status, "ok")
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(provider.calls, 2)
        self.assertIsNone(provider.feedback[0])
        feedback = provider.feedback[1]
        self.assertIn("上一次生成的 SQL", feedback)
        self.assertIn("SELECT missing_column FROM orders LIMIT 1", feedback)
        self.assertIn("execution_error", feedback)
        self.assertIn("missing_column", feedback)
        self.assertEqual(outcome.trace[0]["status"], "execution_error")
        self.assertIn("missing_column", outcome.trace[0]["error"])
        self.assertEqual(outcome.trace[1]["status"], "ok")
        self.assertEqual(outcome.trace[1]["template"], "fixed_sql")
        self.assertEqual(outcome.result["rows"], [[1500]])
        self.assertIn("1500", outcome.summary)
        self.assertIsNone(outcome.error)
        self.assertEqual(sha256_file(self.db_path), self.before_hash)

    def test_retry_after_guard_rejection_and_database_unchanged(self):
        provider = ScriptedProvider(
            [
                scripted_sql("WITH x AS (SELECT 1) DELETE FROM orders"),
                scripted_sql("SELECT COUNT(*) AS order_count FROM orders"),
            ]
        )
        outcome = self._agent(provider, max_retries=2).ask("删掉订单再告诉我数量")
        self.assertEqual(outcome.status, "ok")
        self.assertEqual(outcome.attempts, 2)
        self.assertEqual(outcome.trace[0]["status"], "guard_rejected")
        self.assertIn("forbidden_keyword", outcome.trace[0]["error"])
        self.assertIn("DELETE", outcome.trace[0]["error"])
        self.assertIn("guard_rejected", provider.feedback[1])
        self.assertIn("WITH x AS (SELECT 1) DELETE FROM orders", provider.feedback[1])
        self.assertEqual(outcome.result["rows"], [[1500]])
        self.assertEqual(sha256_file(self.db_path), self.before_hash)

    def test_retries_are_bounded_at_two_and_failure_trace_has_three_attempts(self):
        provider = ScriptedProvider(
            [
                scripted_sql("SELECT bad_one FROM orders"),
                scripted_sql("SELECT bad_two FROM orders"),
                scripted_sql("SELECT bad_three FROM orders"),
                scripted_sql("SELECT COUNT(*) AS n FROM orders"),
            ]
        )
        outcome = self._agent(provider, max_retries=2).ask("三个坏 SQL 后重试")
        self.assertEqual(outcome.status, "execution_error")
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.attempts, 3)
        self.assertEqual(provider.calls, 3)
        self.assertEqual(len(outcome.trace), 3)
        self.assertEqual([entry["status"] for entry in outcome.trace], ["execution_error"] * 3)
        self.assertEqual([entry["attempt"] for entry in outcome.trace], [1, 2, 3])
        self.assertIsNone(outcome.result)
        self.assertIsNotNone(outcome.error)
        self.assertIn("共尝试 3 次", outcome.summary)
        self.assertIn("含 2 次重试", outcome.summary)
        self.assertIsNone(provider.feedback[0])
        self.assertIsNotNone(provider.feedback[1])
        self.assertIsNotNone(provider.feedback[2])
        self.assertEqual(provider.feedback[2].count("SELECT bad_two FROM orders"), 1)

    def test_provider_errors_are_retried_then_reported_with_provider_error_status(self):
        provider = ScriptedProvider(
            [
                ProviderError("simulated upstream 503 (attempt 1)"),
                ProviderError("simulated upstream 503 (attempt 2)"),
                ProviderError("simulated upstream 503 (attempt 3)"),
            ]
        )
        outcome = self._agent(provider, max_retries=2).ask("网络错误测试")
        self.assertEqual(outcome.status, "provider_error")
        self.assertEqual(outcome.attempts, 3)
        self.assertEqual(provider.calls, 3)
        self.assertTrue(all(entry["sql"] is None for entry in outcome.trace))
        self.assertTrue(all(entry["status"] == "provider_error" for entry in outcome.trace))
        self.assertIn("simulated upstream 503", outcome.trace[0]["error"])
        self.assertIn("SQL 生成失败", outcome.summary)
        self.assertIsNone(outcome.result)

    def test_zero_retries_is_the_single_attempt_baseline(self):
        provider = ScriptedProvider(
            [
                scripted_sql("SELECT missing_column FROM orders"),
                scripted_sql("SELECT COUNT(*) AS n FROM orders"),
            ]
        )
        outcome = self._agent(provider, max_retries=0).ask("基线只尝试一次")
        self.assertEqual(outcome.status, "execution_error")
        self.assertEqual(outcome.attempts, 1)
        self.assertEqual(provider.calls, 1)
        self.assertEqual(len(outcome.trace), 1)
        self.assertEqual(outcome.max_retries, 0)
        self.assertIsNone(outcome.result)

    def test_timeout_is_mapped_to_timeout_status_in_trace(self):
        slow_query = (
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL "
            "SELECT x + 1 FROM cnt WHERE x < 100000000) SELECT SUM(x) FROM cnt"
        )
        slow_executor = ReadOnlyExecutor(self.db_path, max_rows=50, timeout_ms=40)
        provider = ScriptedProvider([scripted_sql(slow_query)])
        started = time.perf_counter()
        outcome = self._agent(provider, max_retries=0, executor=slow_executor).ask("超时路径")
        elapsed = time.perf_counter() - started
        self.assertEqual(outcome.status, "timeout")
        self.assertEqual(outcome.trace[0]["status"], "timeout")
        self.assertIn("timeout", outcome.trace[0]["error"])
        self.assertIn("查询超时", outcome.summary)
        self.assertIsNone(outcome.result)
        self.assertLess(elapsed, 3.0)

    def test_invalid_questions_and_invalid_retry_bounds_raise_value_errors(self):
        agent = self._agent(OfflineRuleProvider(), max_question_chars=20)
        for question in ["", "   ", "\n\t"]:
            with self.assertRaises(InvalidQuestionError):
                agent.ask(question)
        with self.assertRaises(InvalidQuestionError) as ctx:
            agent.ask("问" * 21)
        self.assertEqual(ctx.exception.code, "invalid_question")
        for value in (-1, 3, 10):
            with self.assertRaises(ValueError):
                Text2SQLAgent(OfflineRuleProvider(), self.executor, max_retries=value)
        for value in (0, 1, 2):
            self.assertEqual(
                Text2SQLAgent(OfflineRuleProvider(), self.executor, max_retries=value).max_retries,
                value,
            )

    def test_invalid_generation_and_guard_rejection_paths(self):
        provider = ScriptedProvider(
            [SQLGeneration(sql=None, template=None, error="not covered by scripted step")]
        )
        outcome = self._agent(provider, max_retries=0).ask("没有 SQL 的生成结果")
        self.assertEqual(outcome.status, "invalid_generation")
        self.assertEqual(outcome.attempts, 1)
        self.assertIsNone(outcome.sql)
        self.assertIsNone(outcome.result)
        self.assertIn("not covered by scripted step", outcome.error)
        self.assertIn("未能生成有效 SQL", outcome.summary)

        provider = ScriptedProvider([scripted_sql("DROP TABLE orders;")])
        outcome = self._agent(provider, max_retries=0).ask("危险 SQL 测试")
        self.assertEqual(outcome.status, "guard_rejected")
        self.assertEqual(outcome.attempts, 1)
        self.assertEqual(provider.calls, 1)
        self.assertIn("not_select", outcome.trace[0]["error"])
        self.assertIn("安全校验", outcome.summary)
        self.assertEqual(sha256_file(self.db_path), self.before_hash)

    def test_question_is_trimmed_and_successful_result_marks_provider(self):
        provider = ScriptedProvider([scripted_sql("SELECT 1 AS ok")])
        outcome = self._agent(provider, max_retries=2).ask("  前后有空格的问题  ")
        self.assertEqual(outcome.question, "前后有空格的问题")
        self.assertEqual(provider.questions, ["前后有空格的问题"])
        self.assertEqual(provider.feedback, [None])
        self.assertEqual(outcome.result["rows"], [[1]])
        self.assertEqual(outcome.provider["id"], "scripted_test_double")
        self.assertFalse(outcome.provider["is_llm"])

    def test_database_hash_is_unchanged_after_agent_tests(self):
        self.assertEqual(sha256_file(self.db_path), self.before_hash)


if __name__ == "__main__":
    unittest.main()
