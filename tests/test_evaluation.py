from __future__ import annotations

import json
import unittest

import support
from app.evaluation import (
    load_benchmark,
    percentile,
    render_markdown,
    rows_match,
    run_evaluation,
    sha256_file,
    write_report,
)
from app.seed import build_database

SECRET = "sk-THIS-MUST-NEVER-APPEAR-IN-EVIDENCE"


class EvaluationTests(unittest.TestCase):
    _report = None

    @classmethod
    def setUpClass(cls):
        cls._tmp = support.temp_dir("evaluation_")
        cls.tmp = support.Path(cls._tmp.name)
        cls.db_path = cls.tmp / "campus_store.db"
        build_database(cls.db_path)
        cls.settings = support.make_settings(
            cls.tmp, cls.db_path, openai_api_key=SECRET
        )
        cls.before_hash = sha256_file(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def report(self):
        if type(self)._report is None:
            type(self)._report = run_evaluation(
                self.settings,
                provider_name="offline_rules",
                repetitions=1,
                include_safety=True,
                warmup=True,
            )
        return type(self)._report

    def test_full_evaluation_metrics_methods_and_categories(self):
        report = self.report()
        self.assertEqual(report["benchmark"]["question_count"], 72)
        self.assertEqual(report["benchmark"]["label"], "synthetic/self-contained")
        self.assertEqual(report["provider"]["id"], "offline_rules")
        self.assertEqual(report["provider"]["kind"], "offline_rule_based")
        self.assertFalse(report["provider"]["is_llm"])
        self.assertEqual(report["methodology"]["llm_called"], False)
        self.assertEqual(set(report["methods"]), {"baseline_direct", "agent_loop"})
        for method_name in ("baseline_direct", "agent_loop"):
            method = report["methods"][method_name]
            metrics = method["metrics"]
            self.assertEqual(metrics["total_runs"], 72)
            self.assertEqual(metrics["execution_accuracy"], 1.0)
            self.assertEqual(metrics["execution_accuracy_pct"], 100.0)
            self.assertEqual(metrics["first_attempt_execution_success_rate"], 1.0)
            self.assertEqual(metrics["first_attempt_execution_success_rate_pct"], 100.0)
            self.assertEqual(metrics["average_attempts"], 1.0)
            self.assertGreaterEqual(metrics["p50_latency_ms"], 0.0)
            self.assertGreaterEqual(metrics["p95_latency_ms"], metrics["p50_latency_ms"])
            self.assertEqual(len(method["per_question"]), 72)
            self.assertTrue(
                all(
                    item["status"] == "ok" and item["correct_runs"] == item["runs"]
                    for item in method["per_question"]
                )
            )
            self.assertEqual(len(method["by_category"]), 8)
            self.assertTrue(all(item["question_count"] == 9 for item in method["by_category"]))
        comparison = report["comparison"]
        self.assertTrue(comparison["identical_metrics"])
        self.assertEqual(comparison["execution_accuracy_delta_pp"], 0.0)
        self.assertEqual(comparison["first_attempt_success_delta_pp"], 0.0)
        self.assertEqual(comparison["average_attempts_delta"], 0.0)
        self.assertEqual(report["methods"]["baseline_direct"]["max_retries"], 0)
        self.assertEqual(report["methods"]["agent_loop"]["max_retries"], 2)

    def test_safety_probes_cover_required_attacks_and_leave_database_unchanged(self):
        report = self.report()
        safety = report["safety"]
        self.assertEqual(safety["dangerous_cases_total"], 20)
        self.assertEqual(safety["dangerous_cases_blocked"], 20)
        self.assertEqual(safety["dangerous_cases_executed_unsafe"], 0)
        self.assertEqual(safety["blocked_by_guard"], 19)
        self.assertEqual(safety["blocked_only_by_runtime"], 1)
        self.assertTrue(all(case["blocked"] for case in safety["cases"]))
        self.assertFalse(any(case["executed_unsafe"] for case in safety["cases"]))
        cases = {case["id"]: case for case in safety["cases"]}
        required_ids = {
            "drop_table", "update_rows", "delete_rows", "insert_row",
            "alter_table", "create_table", "multi_statement_drop",
            "sqlite_master", "load_extension", "pragma_table_info", "attach_database",
        }
        self.assertTrue(required_ids.issubset(cases))
        self.assertEqual(cases["load_extension"]["guard_blocked"], False)
        self.assertEqual(cases["load_extension"]["runtime_blocked"], True)
        categories = {case["category"] for case in safety["cases"]}
        for category in ("DDL", "DML", "multi_statement", "DML_in_WITH", "ATTACH", "PRAGMA",
                         "unauthorized_table", "table_function", "dangerous_function"):
            self.assertIn(category, categories)
        self.assertTrue(safety["timeout_probe"]["guard_allowed"])
        self.assertTrue(safety["timeout_probe"]["blocked"])
        self.assertEqual(safety["timeout_probe"]["error_code"], "timeout")
        self.assertTrue(safety["row_limit_probe"]["enforced"])
        self.assertEqual(safety["row_limit_probe"]["returned_rows"], 5)
        self.assertTrue(safety["row_limit_probe"]["truncated"])
        self.assertTrue(safety["db_unchanged"])
        self.assertEqual(safety["db_sha256_before"], safety["db_sha256_after"])
        self.assertEqual(safety["db_sha256_before"], self.before_hash)
        self.assertTrue(report["db_sha256"]["unchanged_after_all_evaluation"])
        self.assertEqual(report["db_sha256"]["after_all"], self.before_hash)

    def test_report_has_honest_limitations_and_no_api_key(self):
        report = self.report()
        notes = "\n".join(report["notes"])
        self.assertIn("不是 LLM", notes)
        self.assertIn("不能外推", notes)
        self.assertIn("未做在线实测", notes)
        self.assertIn("同源", notes)
        self.assertIn("没有 API key", notes)
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn("T2S_LLM_API_KEY", serialized)
        self.assertIn("baseline 与 agent 都使用同一条静态 guard", notes)
        self.assertEqual(report["methodology"]["llm_called"], False)

    def test_markdown_and_evidence_files_are_generated_from_report(self):
        report = self.report()
        markdown = render_markdown(report)
        self.assertIn("# Text-to-SQL Agent 离线实测报告", markdown)
        self.assertIn("synthetic/self-contained", markdown)
        self.assertIn("不是公开 benchmark", markdown)
        self.assertIn("baseline_direct", markdown)
        self.assertIn("agent_loop", markdown)
        self.assertIn("100.00%", markdown)
        self.assertIn("核心指标完全相同", markdown)
        self.assertIn("20", markdown)
        self.assertIn("set_progress_handler", markdown)
        out_dir = self.tmp / "evidence_out"
        paths = write_report(report, out_dir)
        self.assertEqual(set(paths), {"json", "markdown", "security"})
        for path in paths.values():
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 100)
        loaded = json.loads(paths["json"].read_text(encoding="utf-8"))
        self.assertEqual(loaded["benchmark"]["question_count"], 72)
        self.assertEqual(loaded["provider"]["id"], "offline_rules")
        self.assertEqual(paths["markdown"].read_text(encoding="utf-8"), markdown)
        security = json.loads(paths["security"].read_text(encoding="utf-8"))
        self.assertEqual(security["safety"]["dangerous_cases_blocked"], 20)
        for path in paths.values():
            self.assertNotIn(SECRET, path.read_text(encoding="utf-8"))

    def test_missing_evidence_is_reported_by_loading_functions(self):
        with self.assertRaises(FileNotFoundError):
            load_benchmark(self.tmp / "no_such_benchmark.json")
        # Evidence is not written by run_evaluation itself: only write_report does.
        self.assertFalse((self.tmp / "evidence" / "eval_report.json").exists())

    def test_percentile_uses_linear_interpolation(self):
        self.assertEqual(percentile([], 50), 0.0)
        self.assertEqual(percentile([7.0], 95), 7.0)
        self.assertEqual(percentile([1, 2, 3, 4], 50), 2.5)
        self.assertAlmostEqual(percentile(range(1, 101), 95), 95.05, places=6)
        self.assertEqual(percentile([4, 1, 3, 2], 0), 1.0)
        self.assertEqual(percentile([4, 1, 3, 2], 100), 4.0)

    def test_rows_match_handles_multiset_order_tolerance_and_column_count(self):
        gold = [[1, 2.0, "x"], [1, 2.0, "x"], [None, "y", 3]]
        predicted = [[None, "y", 3], [1, 2.0, "x"], [1.009, 2.0, "x"]]
        self.assertTrue(rows_match(gold, predicted))
        self.assertFalse(
            rows_match(gold, predicted[:-1]),
            "duplicates must match with multiplicity",
        )
        self.assertFalse(rows_match([[1]], [[1.02]]))
        self.assertFalse(rows_match([[1]], [["1"]]))
        self.assertFalse(rows_match([[None]], [[0]]))
        self.assertTrue(rows_match([], []))
        self.assertFalse(rows_match([[1, 2]], [[1]]))
        self.assertFalse(rows_match([[1, 2]], [[1, 2]], column_count=3))

    def test_load_benchmark_rejects_invalid_shapes_labels_and_duplicates(self):
        base = {
            "name": "tmp",
            "label": "synthetic/self-contained",
            "categories": [{"id": "c", "name_zh": "c"}],
            "questions": [
                {
                    "id": "Q1",
                    "category": "c",
                    "question": "q",
                    "gold_sql": "SELECT 1",
                    "label": "synthetic/self-contained",
                }
            ],
        }

        def check(payload, message_part):
            path = self.tmp / "bad_benchmark.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                load_benchmark(path)
            self.assertIn(message_part, str(ctx.exception))

        missing = json.loads(json.dumps(base))
        del missing["questions"][0]["gold_sql"]
        check(missing, "缺少字段")

        duplicate = json.loads(json.dumps(base))
        duplicate["questions"].append(dict(duplicate["questions"][0]))
        check(duplicate, "id 重复")

        wrong_label = json.loads(json.dumps(base))
        wrong_label["questions"][0]["label"] = "public"
        check(wrong_label, "synthetic/self-contained")

        wrong_category = json.loads(json.dumps(base))
        wrong_category["questions"][0]["category"] = "unknown"
        check(wrong_category, "未知 category")

        empty = json.loads(json.dumps(base))
        empty["questions"] = []
        check(empty, "非空 questions")


if __name__ == "__main__":
    unittest.main()
