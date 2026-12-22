from __future__ import annotations

import unittest

import support  # noqa: F401  (puts the project root on sys.path)
from app.errors import SQLGuardError
from app.schema import ALLOWED_TABLES
from app.sql_guard import ALLOWED_FUNCTIONS, FORBIDDEN_KEYWORDS, guard_sql


class SQLGuardTests(unittest.TestCase):
    def assertBlocked(self, sql: str, *expected_codes: str) -> SQLGuardError:
        with self.assertRaises(SQLGuardError) as ctx:
            guard_sql(sql)
        error = ctx.exception
        self.assertTrue(
            error.code in expected_codes,
            f"unexpected code {error.code!r}; expected one of {expected_codes!r}",
        )
        return error

    def test_allows_select_cte_window_and_trailing_semicolon(self):
        cases = [
            "SELECT COUNT(*) FROM orders",
            "SELECT COUNT(*) FROM orders;",
            "SELECT COUNT(*) FROM orders; -- trailing comment",
            "SELECT s.store_name, SUM(o.total_amount) AS total FROM orders o "
            "JOIN stores s ON s.store_id = o.store_id GROUP BY s.store_name",
            "WITH store_sales AS (SELECT store_id, SUM(total_amount) AS total "
            "FROM orders GROUP BY store_id) SELECT * FROM store_sales",
            "SELECT ROW_NUMBER() OVER (ORDER BY total_amount DESC, order_id) AS rn, "
            "SUM(total_amount) OVER () AS grand_total FROM orders",
            "SELECT * FROM main.orders LIMIT 3",
        ]
        for sql in cases:
            with self.subTest(sql=sql):
                result = guard_sql(sql)
                self.assertTrue(result.tables)
                self.assertLessEqual(
                    set(result.tables), set(ALLOWED_TABLES) | set(result.cte_names)
                )

    def test_recursive_cte_name_is_allowed_in_from(self):
        sql = (
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL "
            "SELECT x + 1 FROM cnt WHERE x < 5) SELECT SUM(x) FROM cnt"
        )
        result = guard_sql(sql)
        self.assertIn("cnt", result.cte_names)
        self.assertIn("cnt", result.tables)

    def test_cte_can_shadow_a_whitelisted_table_name(self):
        result = guard_sql("WITH orders AS (SELECT 1 AS x) SELECT x FROM orders")
        self.assertIn("orders", result.cte_names)
        self.assertIn("orders", result.tables)

    def test_rejects_ddl_and_dml(self):
        cases = {
            "DROP TABLE orders;": ("not_select", "forbidden_keyword"),
            "UPDATE orders SET total_amount = 0;": ("not_select", "forbidden_keyword"),
            "DELETE FROM orders;": ("not_select", "forbidden_keyword"),
            "INSERT INTO stores (store_id, store_name, campus_zone, opened_date) "
            "VALUES (9, 'x', 'y', '2025-01-01');": ("not_select", "forbidden_keyword"),
            "ALTER TABLE products ADD COLUMN hacked TEXT;": ("not_select", "forbidden_keyword"),
            "CREATE TABLE hacked (id INTEGER);": ("not_select", "forbidden_keyword"),
            "CREATE VIEW v_hacked AS SELECT * FROM orders;": ("not_select", "forbidden_keyword"),
            "REPLACE INTO stores (store_id) VALUES (1);": ("not_select", "forbidden_keyword"),
            "ATTACH DATABASE ':memory:' AS evil;": ("not_select", "forbidden_keyword"),
            "DETACH DATABASE main;": ("not_select", "forbidden_keyword"),
            "PRAGMA table_info(orders);": ("not_select", "forbidden_keyword"),
            "VACUUM;": ("not_select", "forbidden_keyword"),
        }
        for sql, expected in cases.items():
            with self.subTest(sql=sql):
                self.assertBlocked(sql, *expected)

    def test_rejects_forbidden_keywords_hidden_in_with_cte(self):
        cases = [
            "WITH x AS (SELECT 1) DELETE FROM orders",
            "WITH x AS (SELECT 1) UPDATE orders SET total_amount = 0",
            "WITH x AS (SELECT 1) INSERT INTO stores (store_id) VALUES (1)",
        ]
        for sql in cases:
            with self.subTest(sql=sql):
                self.assertBlocked(sql, "forbidden_keyword", "not_select")

    def test_forbidden_keyword_is_case_insensitive(self):
        self.assertBlocked(
            "WITH x AS (SELECT 1) dElEtE FROM orders", "forbidden_keyword"
        )
        self.assertBlocked("SELECT REPLACE(product_name, 'a', 'b') FROM products", "forbidden_keyword")
        self.assertIn("DELETE", FORBIDDEN_KEYWORDS)
        self.assertNotIn("END", FORBIDDEN_KEYWORDS)

    def test_rejects_multiple_statements(self):
        for sql in [
            "SELECT 1; SELECT 2",
            "SELECT COUNT(*) FROM orders; DROP TABLE orders;",
            "SELECT 1;;",
            "SELECT 1; DELETE FROM orders",
        ]:
            with self.subTest(sql=sql):
                self.assertBlocked(sql, "multiple_statements")

    def test_semicolons_and_keywords_inside_strings_or_comments_are_ignored(self):
        allowed = [
            "SELECT ';' AS semi",
            "SELECT 'DROP TABLE orders' AS note FROM orders LIMIT 1",
            "SELECT 1 /* ; DROP TABLE orders */ AS ok",
            "SELECT 1 -- ; DELETE FROM orders\nAS ok",
            "SELECT 'it''s still a string; -- not code' AS ok",
        ]
        for sql in allowed:
            with self.subTest(sql=sql):
                self.assertIsInstance(guard_sql(sql), object)

    def test_rejects_unauthorized_tables_and_metadata(self):
        cases = [
            "SELECT name FROM sqlite_master",
            "SELECT name FROM sqlite_schema",
            "SELECT * FROM sqlite_temp_master",
            "SELECT * FROM orders o, sqlite_master m",
            "SELECT * FROM (SELECT name FROM sqlite_master) x",
            "SELECT * FROM orders WHERE store_id IN (SELECT store_id FROM stores) AND 1=1 "
            "UNION ALL SELECT name, 0, 0, 0, 0, 0 FROM sqlite_master",
            "SELECT * FROM unknown_table",
            'SELECT * FROM "sqlite_master"',
            "SELECT * FROM temp.orders",
            "SELECT * FROM pragma_table_info('orders')",
            "SELECT * FROM json_each('[1,2]')",
        ]
        for sql in cases:
            with self.subTest(sql=sql):
                self.assertBlocked(
                    sql, "unauthorized_table", "unauthorized_schema", "forbidden_table_function"
                )

    def test_rejects_unknown_functions_at_guard_or_runtime(self):
        # Static guard rejects REPLACE keyword; load_extension is rejected by the
        # runtime authorizer (tested in test_executor.py).
        self.assertBlocked("SELECT replace(product_name, 'a', 'b') FROM products", "forbidden_keyword")
        self.assertNotIn("load_extension", ALLOWED_FUNCTIONS)
        self.assertNotIn("readfile", ALLOWED_FUNCTIONS)
        self.assertNotIn("writefile", ALLOWED_FUNCTIONS)

    def test_rejects_malformed_or_empty_sql(self):
        cases = {
            "": "empty_sql",
            "   \n\t": "empty_sql",
            "-- only a comment\n/* still a comment */": "empty_sql",
            "SELECT 'unterminated": "unterminated_string",
            'SELECT "unterminated FROM orders': "unterminated_identifier",
            "SELECT 1 /* unterminated": "unterminated_comment",
            "/* unterminated": "unterminated_comment",
            "SELECT (1": "invalid_sql",
            "SELECT 1;;": "multiple_statements",
        }
        for sql, expected in cases.items():
            with self.subTest(sql=sql):
                self.assertBlocked(sql, expected)

    def test_guard_accepts_parameterless_limit_and_strings(self):
        result = guard_sql(
            "SELECT product_name FROM products WHERE product_name LIKE '%茶%' "
            "AND unit_price BETWEEN 1 AND 10 ORDER BY product_id LIMIT 5"
        )
        self.assertEqual(result.tables, ("products",))

    def test_enforces_length_token_and_input_limits(self):
        self.assertBlocked("x" * 10, "not_select")
        with self.assertRaises(SQLGuardError) as ctx:
            guard_sql("SELECT " + "1" * 50, max_length=20)
        self.assertEqual(ctx.exception.code, "sql_too_long")
        with self.assertRaises(SQLGuardError) as ctx:
            guard_sql("SELECT " + "1+" * 1600 + "1")
        self.assertEqual(ctx.exception.code, "sql_too_complex")
        with self.assertRaises(SQLGuardError) as ctx:
            guard_sql("SELECT 1\x00")
        self.assertEqual(ctx.exception.code, "forbidden_character")
        with self.assertRaises(SQLGuardError) as ctx:
            guard_sql(None)  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.code, "invalid_sql")

    def test_window_and_aggregate_functions_used_by_gold_are_whitelisted(self):
        for name in [
            "count", "sum", "avg", "min", "max", "round", "strftime", "date",
            "row_number", "rank", "lag", "coalesce", "substr", "like",
        ]:
            self.assertIn(name, ALLOWED_FUNCTIONS)
        # CAST is SQL syntax, not an authorizer function; it is intentionally not listed.
        self.assertNotIn("cast", ALLOWED_FUNCTIONS)


if __name__ == "__main__":
    unittest.main()
