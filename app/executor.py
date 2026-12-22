"""Read-only SQLite executor with defence-in-depth runtime controls."""

from __future__ import annotations

import math
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import QueryExecutionError, QueryRejectedError, QueryTimeoutError
from .schema import ALLOWED_TABLES
from .sql_guard import ALLOWED_FUNCTIONS


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    elapsed_ms: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "truncated": self.truncated,
        }


def _json_safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int)):
        return value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<blob {len(bytes(value))} bytes>"
    return str(value)


def _short(message: str, limit: int = 400) -> str:
    message = " ".join(str(message).split())
    return message if len(message) <= limit else message[: limit - 3] + "..."


class ReadOnlyExecutor:
    """Execute *already guarded* SQL against a read-only connection.

    The executor is safe even when called without the static guard: it opens
    SQLite with ``mode=ro``, enables ``query_only``, installs an allow-list
    authorizer and bounds both runtime and rows.  The static guard simply
    produces clearer, earlier errors for the analytics subset.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        max_rows: int = 200,
        timeout_ms: int = 2000,
        allowed_tables: frozenset[str] = ALLOWED_TABLES,
        allowed_functions: frozenset[str] = ALLOWED_FUNCTIONS,
    ) -> None:
        if max_rows <= 0:
            raise ValueError("max_rows must be positive")
        if timeout_ms <= 0:
            raise ValueError("timeout_ms must be positive")
        self.db_path = Path(db_path).resolve()
        self.max_rows = int(max_rows)
        self.timeout_ms = int(timeout_ms)
        self._allowed_tables = frozenset(name.lower() for name in allowed_tables)
        self._allowed_functions = frozenset(name.lower() for name in allowed_functions)

    def _connect(self) -> sqlite3.Connection:
        if not self.db_path.is_file():
            raise QueryExecutionError(f"数据库文件不存在：{self.db_path}")
        uri = self.db_path.as_uri() + "?mode=ro"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=2.0, isolation_level=None)
        except sqlite3.Error as exc:  # pragma: no cover - depends on host fs
            raise QueryExecutionError(f"无法以只读方式打开数据库：{exc}") from exc
        try:
            conn.execute("PRAGMA query_only = ON")
            conn.execute("PRAGMA trusted_schema = OFF")
        except sqlite3.Error as exc:  # pragma: no cover
            conn.close()
            raise QueryExecutionError(f"无法设置只读会话：{exc}") from exc
        return conn

    def execute(
        self,
        sql: str,
        *,
        timeout_ms: int | None = None,
        max_rows: int | None = None,
    ) -> QueryResult:
        if not isinstance(sql, str) or not sql.strip():
            raise QueryExecutionError("待执行的 SQL 为空")
        effective_timeout = self.timeout_ms if timeout_ms is None else int(timeout_ms)
        effective_max_rows = self.max_rows if max_rows is None else int(max_rows)
        if effective_timeout <= 0 or effective_max_rows <= 0:
            raise QueryExecutionError("timeout_ms 与 max_rows 必须为正整数")

        started = time.perf_counter()
        deadline = started + effective_timeout / 1000.0
        conn = self._connect()
        denied: dict[str, str | None] = {"reason": None}
        timed_out = {"value": False}

        def authorizer(action, arg1, arg2, dbname, trigger):  # noqa: ANN001
            if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_READ:
                table = (arg1 or "").lower()
                if table and table in self._allowed_tables:
                    return sqlite3.SQLITE_OK
                denied["reason"] = f"读取未授权表被拒绝：{arg1}"
                return sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_FUNCTION:
                function_name = (arg2 or "").lower()
                if function_name in self._allowed_functions:
                    return sqlite3.SQLITE_OK
                denied["reason"] = f"函数调用被拒绝：{arg2}"
                return sqlite3.SQLITE_DENY
            denied["reason"] = f"不允许的 SQLite 操作被拒绝（action={action}）"
            return sqlite3.SQLITE_DENY

        def progress_handler() -> int:
            if timed_out["value"]:
                return 1
            if time.perf_counter() >= deadline:
                timed_out["value"] = True
                return 1
            return 0

        cursor: sqlite3.Cursor | None = None
        try:
            conn.set_authorizer(authorizer)
            conn.set_progress_handler(progress_handler, 1000)
            cursor = conn.cursor()
            cursor.execute(sql)
            columns = [item[0] for item in (cursor.description or ())]
            fetched = cursor.fetchmany(effective_max_rows + 1)
            if timed_out["value"]:
                raise QueryTimeoutError(f"查询超过 {effective_timeout} ms 上限，已中止")
            truncated = len(fetched) > effective_max_rows
            rows = [
                [_json_safe_value(value) for value in row]
                for row in fetched[:effective_max_rows]
            ]
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
            return QueryResult(
                columns=columns,
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
                elapsed_ms=elapsed_ms,
            )
        except QueryTimeoutError:
            raise
        except sqlite3.Error as exc:
            reason = denied["reason"]
            if timed_out["value"] or "interrupted" in str(exc).lower():
                raise QueryTimeoutError(
                    f"查询超过 {effective_timeout} ms 上限，已中止"
                ) from exc
            if reason:
                raise QueryRejectedError(reason) from exc
            raise QueryExecutionError(f"SQL 执行失败：{_short(exc)}") from exc
        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except sqlite3.Error:
                    pass
            try:
                conn.set_progress_handler(None, 0)
            except sqlite3.Error:
                pass
            conn.close()
