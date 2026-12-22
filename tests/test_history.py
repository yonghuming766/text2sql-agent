from __future__ import annotations

import unittest

import support
from app.history import HistoryStore


def _outcome(question: str, status: str = "ok", provider_is_llm: bool = False) -> dict:
    return {
        "question": question,
        "status": status,
        "provider": {
            "id": "offline_rules",
            "kind": "offline_rule_based",
            "is_llm": provider_is_llm,
        },
        "attempts": 1,
        "elapsed_ms": 1.25,
        "sql": "SELECT 1 AS ok",
        "explanation": "deterministic explanation",
        "summary": "查询成功，返回 1 行。",
        "error": None if status == "ok" else "some failure",
        "trace": [
            {
                "attempt": 1,
                "sql": "SELECT 1 AS ok",
                "status": status,
                "latency_ms": 1.0,
                "error": None if status == "ok" else "some failure",
                "provider": "offline_rules",
                "template": "test",
            }
        ],
        "result": {"columns": ["ok"], "rows": [[1]], "row_count": 1, "truncated": False},
    }


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = support.temp_dir("history_")
        self.tmp = support.Path(self._tmp.name)
        self.store = HistoryStore(self.tmp / "history.db")

    def tearDown(self):
        self._tmp.cleanup()

    def test_add_list_count_newest_first_and_json_roundtrip(self):
        first = self.store.add(_outcome("问题一"))
        second = self.store.add(_outcome("问题二", status="failed"))
        third = self.store.add(_outcome("问题三", provider_is_llm=True))
        self.assertEqual([first, second, third], [1, 2, 3])
        self.assertEqual(self.store.count(), 3)
        items = self.store.list(limit=2)
        self.assertEqual([item["id"] for item in items], [3, 2])
        self.assertEqual(items[1]["question"], "问题二")
        self.assertEqual(items[1]["status"], "failed")
        self.assertEqual(items[1]["trace"][0]["status"], "failed")
        self.assertEqual(items[0]["provider"]["is_llm"], True)
        self.assertTrue(items[0]["provider"]["is_llm"])
        self.assertEqual(items[1]["result"]["rows"], [[1]])
        self.assertEqual(items[1]["attempts"], 1)
        self.assertAlmostEqual(items[1]["latency_ms"], 1.25)
        self.assertEqual(items[1]["error"], "some failure")

    def test_history_persists_across_store_instances(self):
        self.store.add(_outcome("持久化的问题"))
        reopened = HistoryStore(self.tmp / "history.db")
        items = reopened.list(limit=10)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["question"], "持久化的问题")
        self.assertEqual(reopened.count(), 1)

    def test_limit_is_clamped_and_empty_store_is_empty(self):
        self.assertEqual(self.store.list(), [])
        self.assertEqual(self.store.count(), 0)
        for index in range(3):
            self.store.add(_outcome(f"问题{index}"))
        self.assertEqual(len(self.store.list(limit=0)), 1)
        self.assertEqual(len(self.store.list(limit=1)), 1)
        self.assertEqual(len(self.store.list(limit=1000)), 3)

    def test_clear_empties_history_without_touching_other_files(self):
        self.store.add(_outcome("待清空"))
        self.store.clear()
        self.assertEqual(self.store.count(), 0)
        self.assertEqual(self.store.list(), [])
        self.assertTrue((self.tmp / "history.db").is_file())

    def test_failed_outcome_without_result_is_stored(self):
        outcome = _outcome("失败的查询", status="guard_rejected")
        outcome["result"] = None
        self.store.add(outcome)
        item = self.store.list(limit=1)[0]
        self.assertEqual(item["status"], "guard_rejected")
        self.assertIsNone(item["result"])
        self.assertEqual(item["error"], "some failure")


if __name__ == "__main__":
    unittest.main()
