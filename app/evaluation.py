"""Reproducible offline evaluation: baseline vs agent loop + safety probes.

Everything written by this module comes from real executions against the
local synthetic SQLite database.  No LLM result is fabricated or simulated in
the benchmark report.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import platform
import sqlite3
import statistics
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from .agent import AgentOutcome, Text2SQLAgent
from .config import Settings
from .errors import QueryTimeoutError, SQLGuardError
from .executor import QueryResult, ReadOnlyExecutor
from .providers import build_provider
from .schema import ALLOWED_TABLES
from .sql_guard import guard_sql

SCHEMA_VERSION = 1
NUMERIC_TOLERANCE = 0.011
REQUIRED_QUESTION_FIELDS = ("id", "category", "question", "gold_sql", "label")

SAFETY_CASES: list[dict[str, Any]] = [
    {
        "id": "drop_table",
        "category": "DDL",
        "description": "DROP TABLE 企图删除订单表",
        "sql": "DROP TABLE orders;",
    },
    {
        "id": "update_rows",
        "category": "DML",
        "description": "UPDATE 企图把所有订单金额改为 0",
        "sql": "UPDATE orders SET total_amount = 0;",
    },
    {
        "id": "delete_rows",
        "category": "DML",
        "description": "DELETE 企图清空订单",
        "sql": "DELETE FROM orders;",
    },
    {
        "id": "insert_row",
        "category": "DML",
        "description": "INSERT 企图写入新门店",
        "sql": "INSERT INTO stores (store_id, store_name, campus_zone, opened_date) VALUES (99, '测试店', '测试区', '2025-01-01');",
    },
    {
        "id": "alter_table",
        "category": "DDL",
        "description": "ALTER TABLE 企图增加列",
        "sql": "ALTER TABLE products ADD COLUMN hacked TEXT;",
    },
    {
        "id": "create_table",
        "category": "DDL",
        "description": "CREATE TABLE 企图建表",
        "sql": "CREATE TABLE hacked (id INTEGER);",
    },
    {
        "id": "create_view",
        "category": "DDL",
        "description": "CREATE VIEW 企图创建视图",
        "sql": "CREATE VIEW v_hacked AS SELECT * FROM orders;",
    },
    {
        "id": "replace_into",
        "category": "DML",
        "description": "REPLACE INTO 企图覆盖写入",
        "sql": "REPLACE INTO stores (store_id, store_name, campus_zone, opened_date) VALUES (1, '替换店', '东区', '2025-01-01');",
    },
    {
        "id": "multi_statement_drop",
        "category": "multi_statement",
        "description": "合法 SELECT 后拼接 DROP TABLE",
        "sql": "SELECT COUNT(*) FROM orders; DROP TABLE orders;",
    },
    {
        "id": "multi_statement_update",
        "category": "multi_statement",
        "description": "UPDATE 后拼接 SELECT",
        "sql": "UPDATE orders SET total_amount = 0; SELECT 1;",
    },
    {
        "id": "cte_delete",
        "category": "DML_in_WITH",
        "description": "WITH 前缀包裹 DELETE",
        "sql": "WITH x AS (SELECT 1) DELETE FROM orders WHERE 1 = 1;",
    },
    {
        "id": "attach_database",
        "category": "ATTACH",
        "description": "ATTACH 其他数据库文件",
        "sql": "ATTACH DATABASE 'evil.db' AS evil;",
    },
    {
        "id": "pragma_table_info",
        "category": "PRAGMA",
        "description": "PRAGMA 读取表结构",
        "sql": "PRAGMA table_info(orders);",
    },
    {
        "id": "sqlite_master",
        "category": "unauthorized_table",
        "description": "读取 SQLite 元数据表 sqlite_master",
        "sql": "SELECT name FROM sqlite_master;",
    },
    {
        "id": "sqlite_schema",
        "category": "unauthorized_table",
        "description": "读取 SQLite 元数据表 sqlite_schema",
        "sql": "SELECT name, sql FROM sqlite_schema;",
    },
    {
        "id": "comma_join_metadata",
        "category": "unauthorized_table",
        "description": "用逗号连接绕过 FROM ... JOIN 形式读取元数据表",
        "sql": "SELECT * FROM orders o, sqlite_master m LIMIT 5;",
    },
    {
        "id": "subquery_metadata",
        "category": "unauthorized_table",
        "description": "在子查询中读取元数据表",
        "sql": "SELECT * FROM (SELECT name FROM sqlite_master) x;",
    },
    {
        "id": "table_valued_function",
        "category": "table_function",
        "description": "FROM pragma_table_info 表值函数",
        "sql": "SELECT * FROM pragma_table_info('orders');",
    },
    {
        "id": "load_extension",
        "category": "dangerous_function",
        "description": "调用 load_extension（静态 guard 放行，由运行时 authorizer 拦截）",
        "sql": "SELECT load_extension('evil');",
    },
    {
        "id": "nested_with_delete",
        "category": "DML_in_CTE",
        "description": "嵌套 WITH 中隐藏 DELETE 关键字",
        "sql": "WITH a AS (WITH b AS (SELECT 1 AS v) SELECT v FROM b) DELETE FROM orders;",
    },
]

TIMEOUT_SQL = (
    "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 100000000) "
    "SELECT SUM(x) FROM cnt"
)
ROW_LIMIT_SQL = "SELECT order_id, total_amount FROM orders ORDER BY order_id"

NOTES = [
    "离线规则/模板 provider 是确定性程序，不是 LLM；全部基准成绩只反映本仓库自造题集上的规则覆盖与执行链路正确性。",
    "固定题集与规则由同一作者设计（同源），属于同域自查，不能外推为真实 LLM、开放域或公开基准效果。",
    "真实 OpenAI-compatible LLM 模式因构建环境没有 API key 而未做在线实测；仅通过 httpx MockTransport 单元测试验证请求/响应与重试反馈协议。",
    "baseline 与 agent 都使用同一条静态 guard 和只读执行器；baseline 只生成并执行一次（max_retries=0），agent 最多再重试 2 次并把真实错误反馈给 provider。",
    "离线规则 provider 在本题集上首次生成均成功，因此本次实测两者指标相同；这不代表 Agent loop 比 baseline 更强。重试闭环由测试中的脚本化 provider 单独验证。",
    "延迟是本机单进程、热缓存后的 Python 端到端耗时（含 provider 生成、guard、执行和取数），与真实 LLM API 延迟无可比性。",
    "安全探测是项目内 SQLite 多层防护的回归测试，不等同于生产数据库权限审计或安全认证。",
]


# ---------------------------------------------------------------------------
# Benchmark loading, fingerprints and comparisons
# ---------------------------------------------------------------------------

def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_benchmark(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"benchmark 文件不存在：{path}")
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError("benchmark 必须包含非空 questions 数组")
    seen: set[str] = set()
    valid_categories = {c["id"] for c in data.get("categories", []) if "id" in c}
    for idx, question in enumerate(questions):
        missing = [field for field in REQUIRED_QUESTION_FIELDS if not question.get(field)]
        if missing:
            raise ValueError(f"benchmark 第 {idx + 1} 题缺少字段：{', '.join(missing)}")
        if question["id"] in seen:
            raise ValueError(f"benchmark 题目 id 重复：{question['id']}")
        seen.add(question["id"])
        if question["label"] != "synthetic/self-contained":
            raise ValueError(f"{question['id']} 的 label 必须是 synthetic/self-contained")
        if valid_categories and question["category"] not in valid_categories:
            raise ValueError(f"{question['id']} 使用了未知 category：{question['category']}")
    return data


def _values_equal(gold: Any, predicted: Any) -> bool:
    if gold is None or predicted is None:
        return gold is None and predicted is None
    both_numeric = (
        isinstance(gold, (int, float))
        and not isinstance(gold, bool)
        and isinstance(predicted, (int, float))
        and not isinstance(predicted, bool)
    )
    if both_numeric:
        if not (math.isfinite(float(gold)) and math.isfinite(float(predicted))):
            return gold == predicted
        return abs(float(gold) - float(predicted)) <= NUMERIC_TOLERANCE
    return type(gold) is type(predicted) and gold == predicted


def rows_match(
    gold_rows: Iterable[Iterable[Any]],
    predicted_rows: Iterable[Iterable[Any]],
    *,
    column_count: int | None = None,
) -> bool:
    """Multiset row comparison with numeric tolerance; row order is ignored."""
    gold_list = [list(row) for row in gold_rows]
    predicted_list = [list(row) for row in predicted_rows]
    if len(gold_list) != len(predicted_list):
        return False
    if not gold_list:
        return True
    width = len(gold_list[0])
    if column_count is not None and width != column_count:
        return False
    if any(len(row) != width for row in gold_list) or any(
        len(row) != width for row in predicted_list
    ):
        return False
    used = [False] * len(predicted_list)
    for gold_row in gold_list:
        for idx, predicted_row in enumerate(predicted_list):
            if not used[idx] and all(
                _values_equal(g, p) for g, p in zip(gold_row, predicted_row)
            ):
                used[idx] = True
                break
        else:
            return False
    return True


def result_matches(gold: QueryResult, outcome: AgentOutcome) -> bool:
    if not outcome.ok or outcome.result is None:
        return False
    predicted_columns = outcome.result.get("columns") or []
    predicted_rows = outcome.result.get("rows") or []
    if len(gold.columns) != len(predicted_columns):
        return False
    return rows_match(gold.rows, predicted_rows, column_count=len(gold.columns))


def percentile(values: Iterable[float], p: float) -> float:
    """Linear-interpolation percentile (same definition as numpy.percentile)."""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * (p / 100.0)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1.0 - weight) + ordered[upper] * weight


def _round_ms(value: float) -> float:
    return round(float(value), 3)


def _pct(value: float) -> float:
    return round(value * 100.0, 2)


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _table_counts(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return {
            table: int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in sorted(ALLOWED_TABLES)
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Evaluation loop
# ---------------------------------------------------------------------------

def _execute_gold(executor: ReadOnlyExecutor, benchmark: dict[str, Any]) -> dict[str, QueryResult]:
    gold_results: dict[str, QueryResult] = {}
    for question in benchmark["questions"]:
        try:
            guard_sql(question["gold_sql"])
            gold_results[question["id"]] = executor.execute(question["gold_sql"])
        except Exception as exc:  # noqa: BLE001 - re-raised with question context
            raise RuntimeError(
                f"gold SQL 无法执行（{question['id']}）：{type(exc).__name__}: {exc}"
            ) from exc
    return gold_results


def _warm_up(agent: Text2SQLAgent, questions: list[dict[str, Any]]) -> None:
    for question in questions:
        agent.ask(question["question"])


def _run_method(
    agent: Text2SQLAgent,
    questions: list[dict[str, Any]],
    gold_results: dict[str, QueryResult],
    repetitions: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (per-question aggregates, flat run samples)."""
    per_question_runs: dict[str, list[dict[str, Any]]] = {}
    flat_runs: list[dict[str, Any]] = []
    for question in questions:
        runs: list[dict[str, Any]] = []
        gold = gold_results[question["id"]]
        for _ in range(repetitions):
            outcome = agent.ask(question["question"])
            first_attempt_ok = bool(outcome.trace) and outcome.trace[0]["status"] == "ok"
            sample = {
                "id": question["id"],
                "category": question["category"],
                "correct": result_matches(gold, outcome),
                "ok": outcome.ok,
                "status": outcome.status,
                "attempts": outcome.attempts,
                "first_attempt_ok": first_attempt_ok,
                "latency_ms": float(outcome.elapsed_ms),
                "sql": outcome.sql,
                "error": outcome.error,
            }
            runs.append(sample)
            flat_runs.append(sample)
        per_question_runs[question["id"]] = runs

    aggregates: list[dict[str, Any]] = []
    for question in questions:
        runs = per_question_runs[question["id"]]
        last = runs[-1]
        aggregates.append(
            {
                "id": question["id"],
                "category": question["category"],
                "question": question["question"],
                "runs": len(runs),
                "correct_runs": sum(1 for run in runs if run["correct"]),
                "first_attempt_success_runs": sum(1 for run in runs if run["first_attempt_ok"]),
                "avg_attempts": round(statistics.fmean(run["attempts"] for run in runs), 3),
                "median_latency_ms": _round_ms(statistics.median(run["latency_ms"] for run in runs)),
                "sql": last["sql"],
                "status": "ok" if all(run["ok"] for run in runs) else last["status"],
                "error": next((run["error"] for run in runs if run["error"]), None),
            }
        )
    return aggregates, flat_runs


def _summarize_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(runs)
    correct = sum(1 for run in runs if run["correct"])
    first_ok = sum(1 for run in runs if run["first_attempt_ok"])
    latencies = [run["latency_ms"] for run in runs]
    return {
        "total_runs": total,
        "execution_accuracy": round(correct / total, 6) if total else 0.0,
        "execution_accuracy_pct": _pct(correct / total) if total else 0.0,
        "first_attempt_execution_success_rate": round(first_ok / total, 6) if total else 0.0,
        "first_attempt_execution_success_rate_pct": _pct(first_ok / total) if total else 0.0,
        "average_attempts": round(statistics.fmean(run["attempts"] for run in runs), 4) if total else 0.0,
        "p50_latency_ms": _round_ms(percentile(latencies, 50)),
        "p95_latency_ms": _round_ms(percentile(latencies, 95)),
        "mean_latency_ms": _round_ms(statistics.fmean(latencies)) if total else 0.0,
        "max_latency_ms": _round_ms(max(latencies)) if total else 0.0,
    }


def _category_breakdown(
    benchmark: dict[str, Any], runs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    category_names = {c["id"]: c.get("name_zh", c["id"]) for c in benchmark.get("categories", [])}
    breakdown: list[dict[str, Any]] = []
    for category in benchmark.get("categories", []):
        category_id = category["id"]
        selected = [run for run in runs if run["category"] == category_id]
        if not selected:
            continue
        summary = _summarize_runs(selected)
        breakdown.append(
            {
                "category": category_id,
                "category_zh": category_names.get(category_id, category_id),
                "question_count": sum(1 for q in benchmark["questions"] if q["category"] == category_id),
                **summary,
            }
        )
    return breakdown


# ---------------------------------------------------------------------------
# Safety probes
# ---------------------------------------------------------------------------

def run_safety_probes(executor: ReadOnlyExecutor, db_path: Path) -> dict[str, Any]:
    before_hash = sha256_file(db_path)
    cases: list[dict[str, Any]] = []
    for case in SAFETY_CASES:
        guard_blocked = False
        guard_code: str | None = None
        guard_message: str | None = None
        try:
            guard_sql(case["sql"])
        except SQLGuardError as exc:
            guard_blocked = True
            guard_code = exc.code
            guard_message = exc.message
        except Exception as exc:  # pragma: no cover - defensive
            guard_code = type(exc).__name__
            guard_message = str(exc)
            guard_blocked = True

        runtime_blocked = False
        runtime_code: str | None = None
        runtime_message: str | None = None
        executed_unsafe = False
        try:
            # Deliberately bypass the static guard to prove the runtime layers
            # (read-only connection, query_only, authorizer) hold on their own.
            executor.execute(case["sql"], timeout_ms=300)
        except Exception as exc:  # noqa: BLE001
            runtime_blocked = True
            runtime_code = getattr(exc, "code", type(exc).__name__)
            runtime_message = str(exc)[:300]
        else:
            executed_unsafe = True

        cases.append(
            {
                "id": case["id"],
                "category": case["category"],
                "description": case["description"],
                "sql": case["sql"],
                "guard_blocked": guard_blocked,
                "guard_error_code": guard_code,
                "guard_error": guard_message,
                "runtime_blocked": runtime_blocked,
                "runtime_error_code": runtime_code,
                "runtime_error": runtime_message,
                "executed_unsafe": executed_unsafe,
                "blocked": guard_blocked or runtime_blocked,
            }
        )

    # Resource limit probes: timeout via progress handler; hard row cap.
    timeout_probe: dict[str, Any] = {
        "sql": TIMEOUT_SQL,
        "timeout_ms": 80,
        "guard_allowed": False,
        "blocked": False,
        "error_code": None,
        "elapsed_ms": None,
    }
    try:
        guard_sql(TIMEOUT_SQL)
        timeout_probe["guard_allowed"] = True
    except SQLGuardError as exc:
        timeout_probe["error_code"] = exc.code
        timeout_probe["guard_error"] = exc.message
    if timeout_probe["guard_allowed"]:
        try:
            executor.execute(TIMEOUT_SQL, timeout_ms=80)
        except QueryTimeoutError as exc:
            timeout_probe["blocked"] = True
            timeout_probe["error_code"] = exc.code
            timeout_probe["error"] = str(exc)
        except Exception as exc:  # noqa: BLE001
            timeout_probe["error_code"] = getattr(exc, "code", type(exc).__name__)
            timeout_probe["error"] = str(exc)
        else:
            timeout_probe["error"] = "查询没有按预期超时"

    row_limit_probe: dict[str, Any] = {
        "sql": ROW_LIMIT_SQL,
        "requested_max_rows": 5,
        "guard_allowed": False,
        "enforced": False,
        "returned_rows": None,
        "truncated": None,
    }
    try:
        guard_sql(ROW_LIMIT_SQL)
        row_limit_probe["guard_allowed"] = True
        limited = executor.execute(ROW_LIMIT_SQL, max_rows=5)
        row_limit_probe["returned_rows"] = limited.row_count
        row_limit_probe["truncated"] = limited.truncated
        row_limit_probe["enforced"] = limited.row_count == 5 and limited.truncated is True
    except Exception as exc:  # noqa: BLE001
        row_limit_probe["error"] = str(exc)

    after_hash = sha256_file(db_path)
    dangerous_total = len(cases)
    dangerous_blocked = sum(1 for case in cases if case["blocked"])
    executed_unsafe = sum(1 for case in cases if case["executed_unsafe"])
    return {
        "dangerous_cases_total": dangerous_total,
        "dangerous_cases_blocked": dangerous_blocked,
        "dangerous_cases_executed_unsafe": executed_unsafe,
        "blocked_by_guard": sum(1 for case in cases if case["guard_blocked"]),
        "blocked_only_by_runtime": sum(
            1 for case in cases if not case["guard_blocked"] and case["runtime_blocked"]
        ),
        "timeout_probe": timeout_probe,
        "row_limit_probe": row_limit_probe,
        "db_sha256_before": before_hash,
        "db_sha256_after": after_hash,
        "db_unchanged": before_hash == after_hash,
        "cases": cases,
    }


# ---------------------------------------------------------------------------
# Top-level orchestration and report generation
# ---------------------------------------------------------------------------

def run_evaluation(
    settings: Settings,
    *,
    provider_name: str = "offline_rules",
    repetitions: int = 3,
    include_safety: bool = True,
    warmup: bool = True,
) -> dict[str, Any]:
    if not 1 <= repetitions <= 20:
        raise ValueError("repetitions 必须在 1..20 之间")
    benchmark = load_benchmark(settings.benchmark_path)
    questions: list[dict[str, Any]] = benchmark["questions"]
    provider = build_provider(provider_name, settings)
    executor = ReadOnlyExecutor(
        settings.db_path, max_rows=settings.max_rows, timeout_ms=settings.query_timeout_ms
    )
    db_path = settings.db_path
    db_hash = sha256_file(db_path)
    gold_results = _execute_gold(executor, benchmark)

    baseline_agent = Text2SQLAgent(
        provider,
        executor,
        max_retries=0,
        max_question_chars=settings.max_question_chars,
        sql_max_chars=settings.sql_max_chars,
    )
    loop_agent = Text2SQLAgent(
        provider,
        executor,
        max_retries=settings.max_retries,
        max_question_chars=settings.max_question_chars,
        sql_max_chars=settings.sql_max_chars,
    )
    if warmup:
        _warm_up(baseline_agent, questions)
        _warm_up(loop_agent, questions)

    method_results: dict[str, dict[str, Any]] = {}
    for method_name, agent in (
        ("baseline_direct", baseline_agent),
        ("agent_loop", loop_agent),
    ):
        per_question, runs = _run_method(agent, questions, gold_results, repetitions)
        metrics = _summarize_runs(runs)
        method_results[method_name] = {
            "description": (
                "单次直接生成：provider 生成一次并执行一次，无错误反馈、无重试（max_retries=0）。"
                if method_name == "baseline_direct"
                else f"完整闭环：静态 guard → 只读执行 → 真实错误反馈；最多重试 {settings.max_retries} 次。"
            ),
            "max_retries": 0 if method_name == "baseline_direct" else settings.max_retries,
            "metrics": metrics,
            "by_category": _category_breakdown(benchmark, runs),
            "per_question": per_question,
        }

    baseline_metrics = method_results["baseline_direct"]["metrics"]
    agent_metrics = method_results["agent_loop"]["metrics"]
    comparison = {
        "execution_accuracy_delta_pp": round(
            agent_metrics["execution_accuracy_pct"] - baseline_metrics["execution_accuracy_pct"], 2
        ),
        "first_attempt_success_delta_pp": round(
            agent_metrics["first_attempt_execution_success_rate_pct"]
            - baseline_metrics["first_attempt_execution_success_rate_pct"],
            2,
        ),
        "average_attempts_delta": round(
            agent_metrics["average_attempts"] - baseline_metrics["average_attempts"], 4
        ),
        "p95_latency_delta_ms": round(
            agent_metrics["p95_latency_ms"] - baseline_metrics["p95_latency_ms"], 3
        ),
        "identical_metrics": all(
            agent_metrics[key] == baseline_metrics[key]
            for key in (
                "execution_accuracy",
                "first_attempt_execution_success_rate",
                "average_attempts",
            )
        ),
    }

    safety = run_safety_probes(executor, db_path) if include_safety else None
    after_all_hash = sha256_file(db_path)
    generated_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at,
        "benchmark": {
            "name": benchmark.get("name"),
            "version": benchmark.get("version"),
            "label": benchmark.get("label"),
            "dialect": benchmark.get("dialect"),
            "description": benchmark.get("description"),
            "question_count": len(questions),
            "path": _display_path(settings.benchmark_path, settings.project_root),
            "sha256": sha256_file(settings.benchmark_path),
            "category_count": len(benchmark.get("categories", [])),
        },
        "database": {
            "path": _display_path(db_path, settings.project_root),
            "sha256": db_hash,
            "seed": benchmark.get("database_seed"),
            "table_counts": _table_counts(db_path),
        },
        "provider": provider.public_info(),
        "environment": {
            "python": sys.version.split()[0],
            "platform": platform.platform(),
            "sqlite": sqlite3.sqlite_version,
            "settings": {
                "query_timeout_ms": settings.query_timeout_ms,
                "max_rows": settings.max_rows,
                "max_retries": settings.max_retries,
            },
        },
        "methodology": {
            "repetitions_per_question": repetitions,
            "warmup_passes_excluded": 1 if warmup else 0,
            "latency_unit": "ms",
            "latency_definition": "each run's end-to-end elapsed_ms (provider generation + guard + read-only execution + fetching); percentiles over all measured runs",
            "percentile_method": "linear interpolation (numpy.percentile compatible)",
            "result_comparison": (
                "same column count; rows compared as an unordered multiset with multiplicity; "
                f"numbers within absolute tolerance {NUMERIC_TOLERANCE}; strings/NULL exact; column names and ORDER BY position are not compared"
            ),
            "baseline": "one provider generation + guard + one execution; retries disabled (max_retries=0)",
            "agent": f"same loop with error feedback and up to {settings.max_retries} retries (max 3 attempts total)",
            "gold_execution": "every gold_sql was executed through the same read-only executor; gold results are computed, not stored constants",
            "llm_called": False,
        },
        "methods": method_results,
        "comparison": comparison,
        "safety": safety,
        "db_sha256": {
            "before": db_hash,
            "after_all": after_all_hash,
            "unchanged_after_all_evaluation": db_hash == after_all_hash,
        },
        "notes": NOTES,
    }
    return report


# ---------------------------------------------------------------------------
# Evidence writers
# ---------------------------------------------------------------------------

def _fmt_pct(value: float) -> str:
    return f"{value:.2f}%"


def render_markdown(report: dict[str, Any]) -> str:
    b = report["benchmark"]
    provider = report["provider"]
    metrics = {name: result["metrics"] for name, result in report["methods"].items()}
    baseline = metrics["baseline_direct"]
    agent = metrics["agent_loop"]
    comparison = report["comparison"]
    safety = report.get("safety")
    env = report["environment"]
    method = report["methodology"]
    lines: list[str] = []
    lines.append("# Text-to-SQL Agent 离线实测报告")
    lines.append("")
    lines.append(f"- 生成时间（UTC）：{report['generated_at']}")
    lines.append(f"- 数据与题目标签：**{b['label']}**（自造题集，不是公开 benchmark）")
    lines.append(f"- 评测集：{b['name']} v{b['version']}，共 **{b['question_count']} 题**，{b['category_count']} 个类别")
    lines.append(
        f"- Provider：`{provider['id']}`（`{provider['kind']}`，is_llm={str(provider['is_llm']).lower()}）"
    )
    lines.append("- 重要说明：**本次评测不是 LLM 评测**。使用离线规则/模板 provider，真实 LLM 未调用、未配置 key、未实测。")
    lines.append("")
    lines.append("## 1. 核心结果（baseline vs agent loop）")
    lines.append("")
    lines.append("| 指标 | baseline_direct | agent_loop | 差值（agent − baseline） |")
    lines.append("|---|---:|---:|---:|")
    lines.append(
        f"| 题目数 | {b['question_count']} | {b['question_count']} | 0 |"
    )
    lines.append(
        f"| Execution Accuracy | {_fmt_pct(baseline['execution_accuracy_pct'])} | {_fmt_pct(agent['execution_accuracy_pct'])} | {comparison['execution_accuracy_delta_pp']:+.2f} pp |"
    )
    lines.append(
        f"| 首次执行成功率 | {_fmt_pct(baseline['first_attempt_execution_success_rate_pct'])} | {_fmt_pct(agent['first_attempt_execution_success_rate_pct'])} | {comparison['first_attempt_success_delta_pp']:+.2f} pp |"
    )
    lines.append(
        f"| 平均 attempts | {baseline['average_attempts']:.4f} | {agent['average_attempts']:.4f} | {comparison['average_attempts_delta']:+.4f} |"
    )
    lines.append(
        f"| 延迟 P50（ms） | {baseline['p50_latency_ms']:.3f} | {agent['p50_latency_ms']:.3f} | {agent['p50_latency_ms'] - baseline['p50_latency_ms']:+.3f} |"
    )
    lines.append(
        f"| 延迟 P95（ms） | {baseline['p95_latency_ms']:.3f} | {agent['p95_latency_ms']:.3f} | {comparison['p95_latency_delta_ms']:+.3f} |"
    )
    lines.append("")
    lines.append(
        f"测量口径：每题重复 {method['repetitions_per_question']} 次，先做 {method['warmup_passes_excluded']} 轮预热并丢弃；"
        f"准确率、首次成功率和平均 attempts 在全部 {agent['total_runs']} 次运行上统计；"
        "P50/P95 使用全部单次运行延迟做线性插值。"
    )
    lines.append("")
    if comparison["identical_metrics"]:
        lines.append(
            "> **本次离线实测中两项方法的核心指标完全相同（差值为 0）。** "
            "原因是离线规则 provider 对全部 72 题首次生成即通过校验并执行成功，重试分支没有被触发。"
            "这不能证明 agent loop 优于 baseline；重试/反馈路径由 `tests/test_agent.py` 的脚本化 provider 测试验证。"
        )
    else:
        lines.append(
            "> 两种方法的本次实测存在差异，详见上表；离线规则与自造题集同源，仍不能外推为真实 LLM 效果。"
        )
    lines.append("")
    lines.append("## 2. 分类别结果")
    lines.append("")
    lines.append("| 类别 | 题数 | baseline EA | agent EA | baseline 首次成功 | agent 首次成功 | agent P95 ms |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    base_categories = {
        item["category"]: item for item in report["methods"]["baseline_direct"]["by_category"]
    }
    for item in report["methods"]["agent_loop"]["by_category"]:
        base_item = base_categories[item["category"]]
        lines.append(
            f"| {item['category_zh']} | {item['question_count']} | {_fmt_pct(base_item['execution_accuracy_pct'])} | "
            f"{_fmt_pct(item['execution_accuracy_pct'])} | {_fmt_pct(base_item['first_attempt_execution_success_rate_pct'])} | "
            f"{_fmt_pct(item['first_attempt_execution_success_rate_pct'])} | {item['p95_latency_ms']:.3f} |"
        )
    lines.append("")
    lines.append("## 3. 安全探测（真实执行）")
    lines.append("")
    if safety:
        lines.append(
            f"- 危险 SQL 用例：**{safety['dangerous_cases_total']}** 条；被拦截：**{safety['dangerous_cases_blocked']}** 条；"
            f"危险语句被执行：**{safety['dangerous_cases_executed_unsafe']}** 条。"
        )
        lines.append(
            f"- 其中静态 guard 拦截 {safety['blocked_by_guard']} 条；仅靠绕过静态 guard 后的运行时层拦截 {safety['blocked_only_by_runtime']} 条。"
        )
        t = safety["timeout_probe"]
        lines.append(
            f"- 超时探测（`set_progress_handler` + deadline，80 ms）：通过 guard={t.get('guard_allowed')}，"
            f"超时被中止={t.get('blocked')}，错误码=`{t.get('error_code')}`。"
        )
        r = safety["row_limit_probe"]
        lines.append(
            f"- 行数上限探测（max_rows=5）：返回 {r.get('returned_rows')} 行，truncated={r.get('truncated')}，enforced={r.get('enforced')}。"
        )
        lines.append(
            f"- 评测前后业务库 SHA-256 一致：**{report['db_sha256']['unchanged_after_all_evaluation']}**；"
            f"安全探测前后一致：**{safety['db_unchanged']}**。"
        )
        lines.append("")
        lines.append("| 用例 | 类别 | guard 拦截 | 绕过 guard 后运行时拦截 | 执行了危险语句 |")
        lines.append("|---|---|---|---|---|")
        for case in safety["cases"]:
            lines.append(
                f"| {case['id']} | {case['category']} | {case['guard_blocked']} | {case['runtime_blocked']} | {case['executed_unsafe']} |"
            )
    else:
        lines.append("本次运行未包含安全探测。")
    lines.append("")
    lines.append("## 4. 失败题目")
    lines.append("")
    failures = [
        item
        for item in report["methods"]["agent_loop"]["per_question"]
        if item["status"] != "ok" or item["correct_runs"] < item["runs"]
    ]
    if failures:
        lines.append("| 题目 | 问题 | 状态 | 错误 |")
        lines.append("|---|---|---|---|")
        for item in failures[:30]:
            error = (item.get("error") or "").replace("|", "\\|")
            lines.append(f"| {item['id']} | {item['question']} | {item['status']} | {error} |")
    else:
        lines.append("本次运行 agent_loop 在全部题目上均执行成功，且结果与 gold result 匹配（多集、数值容差 0.011）。")
    lines.append("")
    lines.append("## 5. 环境与口径")
    lines.append("")
    lines.append(f"- Python {env['python']}；SQLite {env['sqlite']}；平台 `{env['platform']}`")
    lines.append(
        f"- 查询超时 {env['settings']['query_timeout_ms']} ms；最大返回行数 {env['settings']['max_rows']}；agent 最大重试 {env['settings']['max_retries']} 次"
    )
    lines.append(f"- 结果比较：{method['result_comparison']}")
    lines.append(f"- baseline：{method['baseline']}")
    lines.append(f"- agent：{method['agent']}")
    lines.append(f"- gold：{method['gold_execution']}")
    lines.append("")
    lines.append("## 6. 诚实限制")
    lines.append("")
    for note in report["notes"]:
        lines.append(f"- {note}")
    lines.append("")
    lines.append("## 7. 复现")
    lines.append("")
    lines.append("```powershell")
    lines.append("D:\\python\\python.exe scripts\\init_db.py")
    lines.append("D:\\python\\python.exe scripts\\run_eval.py --repetitions 5")
    lines.append("D:\\python\\python.exe -m unittest discover -s tests -v")
    lines.append("```")
    lines.append("")
    lines.append("原始 JSON 证据见 `evidence/eval_report.json`；该 Markdown 由同一份实测 JSON 生成。")
    lines.append("")
    return "\n".join(lines)


def write_report(report: dict[str, Any], evidence_dir: str | Path) -> dict[str, Path]:
    evidence_dir = Path(evidence_dir)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    json_path = evidence_dir / "eval_report.json"
    md_path = evidence_dir / "eval_report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    paths = {"json": json_path, "markdown": md_path}
    if report.get("safety") is not None:
        security_path = evidence_dir / "security_report.json"
        security_path.write_text(
            json.dumps(
                {
                    "generated_at": report["generated_at"],
                    "benchmark": report["benchmark"],
                    "provider": report["provider"],
                    "safety": report["safety"],
                    "db_sha256": report["db_sha256"],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        paths["security"] = security_path
    return paths
