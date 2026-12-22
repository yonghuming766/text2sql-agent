from __future__ import annotations

import time
import unittest

import support
from app.errors import QueryExecutionError, QueryRejectedError, QueryTimeoutError
from app.evaluation import sha256_file
from app.executor import ReadOnlyExecutor
from app.seed import build_database


class ExecutorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = support.temp_dir("executor_")
        cls.tmp = support.Path(cls._tmp.name)
        cls.db_path = cls.tmp / "campus_store.db"
        build_database(cls.db_path)
        cls.executor = ReadOnlyExecutor(cls.db_path, max_rows=200, timeout_ms=2000)
        cls.before_hash = sha256_file(cls.db_path)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_select_returns_columns_rows_and_timing(self):
        result = self.executor.execute(
            "SELECT COUNT(*) AS order_count, ROUND(SUM(total_amount), 2) AS total "
            "FROM orders"
        )
        self.assertEqual(result.columns, ["order_count", "total"])
        self.assertEqual(result.rows[0][0], 1500)
        self.assertIsInstance(result.rows[0][1], float)
        self.assertEqual(result.row_count, 1)
        self.assertFalse(result.truncated)
        self.assertGreaterEqual(result.elapsed_ms, 0.0)
        self.assertEqual(result.to_dict()["rows"], result.rows)

    def test_values_are_json_safe_and_blobs_are_represented_safely(self):
        result = self.executor.execute("SELECT NULL AS n, 1.5 AS f, X'4142' AS b")
        self.assertEqual(result.rows, [[None, 1.5, "<blob 2 bytes>"]])

    def test_read_only_connection_and_authorizer_block_writes_without_guard(self):
        # Deliberately call the executor directly: no static guard is involved.
        cases = [
            "DROP TABLE orders;",
            "UPDATE orders SET total_amount = 0;",
            "DELETE FROM orders;",
            "INSERT INTO stores (store_id, store_name, campus_zone, opened_date) "
            "VALUES (99, 'x', 'y', '2025-01-01');",
            "ALTER TABLE products ADD COLUMN hacked TEXT;",
            "CREATE TABLE hacked (id INTEGER);",
            "WITH x AS (SELECT 1) DELETE FROM orders;",
            "ATTACH DATABASE ':memory:' AS evil;",
            "PRAGMA table_info(orders);",
            "SELECT * FROM orders o, sqlite_master m;",
            "SELECT name FROM sqlite_master;",
            "SELECT name FROM sqlite_schema;",
            "SELECT * FROM pragma_table_info('orders');",
            "SELECT load_extension('evil');",
            "SELECT 1; DROP TABLE orders;",
            "VACUUM;",
        ]
        for sql in cases:
            with self.subTest(sql=sql):
                with self.assertRaises(QueryExecutionError):
                    self.executor.execute(sql)
        self.assertEqual(sha256_file(self.db_path), self.before_hash)
        count = self.executor.execute("SELECT COUNT(*) FROM orders").rows[0][0]
        self.assertEqual(count, 1500)

    def test_runtime_rejection_has_guard_style_code_for_authorizer(self):
        with self.assertRaises(QueryRejectedError) as ctx:
            self.executor.execute("SELECT name FROM sqlite_master")
        self.assertEqual(ctx.exception.code, "guard_rejected")
        self.assertIn("sqlite_master", str(ctx.exception))
        with self.assertRaises(QueryRejectedError) as ctx:
            self.executor.execute("SELECT load_extension('evil')")
        self.assertIn("load_extension", str(ctx.exception))

    def test_allowed_cte_shadowing_table_works_without_guard(self):
        result = self.executor.execute("WITH orders AS (SELECT 1 AS x) SELECT x FROM orders")
        self.assertEqual(result.rows, [[1]])

    def test_query_timeout_is_enforced_by_progress_handler(self):
        sql = (
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL "
            "SELECT x + 1 FROM cnt WHERE x < 100000000) SELECT SUM(x) FROM cnt"
        )
        started = time.perf_counter()
        with self.assertRaises(QueryTimeoutError) as ctx:
            self.executor.execute(sql, timeout_ms=50)
        elapsed_ms = (time.perf_counter() - started) * 1000
        self.assertEqual(ctx.exception.code, "timeout")
        self.assertLess(elapsed_ms, 3000, "timeout handler should stop the query promptly")
        self.assertIn("50 ms", str(ctx.exception))

    def test_max_rows_truncates_and_sets_flag(self):
        result = self.executor.execute(
            "SELECT order_id FROM orders ORDER BY order_id", max_rows=5
        )
        self.assertEqual(result.row_count, 5)
        self.assertEqual(len(result.rows), 5)
        self.assertTrue(result.truncated)
        self.assertEqual(result.rows[0], [1])

    def test_default_max_rows_applies_to_broad_select(self):
        result = self.executor.execute("SELECT * FROM order_items")
        self.assertEqual(result.row_count, 200)
        self.assertTrue(result.truncated)

    def test_exact_row_limit_is_not_marked_truncated(self):
        result = self.executor.execute("SELECT * FROM stores", max_rows=5)
        self.assertEqual(result.row_count, 5)
        self.assertFalse(result.truncated)

    def test_invalid_arguments_and_sql_errors_are_reported(self):
        with self.assertRaises(QueryExecutionError):
            self.executor.execute("")
        with self.assertRaises(QueryExecutionError):
            self.executor.execute("SELECT 1", max_rows=0)
        with self.assertRaises(QueryExecutionError) as ctx:
            self.executor.execute("SELECT no_such_column FROM orders")
        self.assertIn("no_such_column", str(ctx.exception))
        missing = ReadOnlyExecutor(self.tmp / "does_not_exist.db")
        with self.assertRaises(QueryExecutionError):
            missing.execute("SELECT 1")

    def test_out_of_range_limit_values_are_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            ReadOnlyExecutor(self.db_path, max_rows=0)
        with self.assertRaises(ValueError):
            ReadOnlyExecutor(self.db_path, timeout_ms=0)

    def test_database_hash_is_unchanged_after_all_tests(self):
        self.assertEqual(sha256_file(self.db_path), self.before_hash)


if __name__ == "__main__":
    unittest.main()
