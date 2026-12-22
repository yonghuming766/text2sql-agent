from __future__ import annotations

import unittest

import support
from app.agent import Text2SQLAgent
from app.evaluation import load_benchmark, result_matches
from app.executor import ReadOnlyExecutor
from app.providers.offline_rules import OfflineRuleProvider
from app.seed import build_database
from app.sql_guard import guard_sql


class BenchmarkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = support.temp_dir("benchmark_")
        cls.tmp = support.Path(cls._tmp.name)
        cls.db_path = cls.tmp / "campus_store.db"
        build_database(cls.db_path)
        cls.executor = ReadOnlyExecutor(cls.db_path, max_rows=200, timeout_ms=2000)
        cls.provider = OfflineRuleProvider()
        cls.benchmark = load_benchmark(support.ROOT / "benchmark" / "questions.json")
        cls.questions = cls.benchmark["questions"]
        cls.gold_results = {}
        for question in cls.questions:
            guard_sql(question["gold_sql"])
            cls.gold_results[question["id"]] = cls.executor.execute(question["gold_sql"])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_benchmark_shape_labels_and_categories(self):
        self.assertEqual(self.benchmark["label"], "synthetic/self-contained")
        self.assertGreaterEqual(len(self.questions), 50)
        self.assertLessEqual(len(self.questions), 80)
        self.assertEqual(len(self.questions), 72)
        self.assertEqual(len(self.benchmark["categories"]), 8)
        ids = [question["id"] for question in self.questions]
        self.assertEqual(len(ids), len(set(ids)))
        categories = {item["id"] for item in self.benchmark["categories"]}
        counts = {}
        for question in self.questions:
            self.assertEqual(question["label"], "synthetic/self-contained")
            self.assertIn(question["category"], categories)
            self.assertTrue(question["question"].strip())
            self.assertTrue(question["gold_sql"].strip())
            counts[question["category"]] = counts.get(question["category"], 0) + 1
        self.assertEqual(counts, {category: 9 for category in categories})

    def test_benchmark_description_is_explicitly_not_public(self):
        description = self.benchmark["description"]
        self.assertIn("自造", description)
        self.assertIn("不是", description)
        self.assertIn("公开基准", description)
        for question in self.questions:
            self.assertNotIn("Spider", question["question"])
            self.assertNotIn("BIRD", question["question"])

    def test_all_gold_sql_are_guarded_and_executable_without_truncation(self):
        for question in self.questions:
            with self.subTest(question=question["id"]):
                result = self.gold_results[question["id"]]
                self.assertIsNotNone(result.columns)
                self.assertGreaterEqual(len(result.columns), 1)
                self.assertFalse(result.truncated, "gold result should fit the row limit")
                self.assertLessEqual(result.row_count, 200)

    def test_offline_provider_answers_every_benchmark_question_correctly(self):
        agent = Text2SQLAgent(self.provider, self.executor, max_retries=0)
        failures = []
        for question in self.questions:
            outcome = agent.ask(question["question"])
            gold = self.gold_results[question["id"]]
            if not result_matches(gold, outcome):
                failures.append(
                    {
                        "id": question["id"],
                        "question": question["question"],
                        "status": outcome.status,
                        "error": outcome.error,
                        "template": outcome.trace[0].get("template") if outcome.trace else None,
                    }
                )
        self.assertEqual(failures, [], f"offline rule coverage failures: {failures[:5]}")

    def test_offline_provider_is_deterministic_and_declares_not_llm(self):
        info = self.provider.public_info()
        self.assertEqual(info["id"], "offline_rules")
        self.assertEqual(info["kind"], "offline_rule_based")
        self.assertFalse(info["is_llm"])
        self.assertIsNone(info["model"])
        self.assertGreaterEqual(self.provider.template_count, 60)
        other = OfflineRuleProvider()
        for question in self.questions[:15]:
            first = self.provider.generate(question["question"])
            second = other.generate(question["question"])
            self.assertEqual(first.sql, second.sql)
            self.assertEqual(first.template, second.template)

    def test_unmatched_natural_language_is_explicitly_not_covered(self):
        generation = self.provider.generate("请分析一下今天股市的走势，并推荐三只股票。")
        self.assertIsNone(generation.sql)
        self.assertIn("未覆盖", generation.error)
        self.assertIn("不是 LLM", generation.error)
        # Used as a fake LLM? No: the answer is explicitly "rule provider did not cover".
        self.assertNotIn("LLM", generation.description or "")


if __name__ == "__main__":
    unittest.main()
