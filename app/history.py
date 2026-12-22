"""Small SQLite-backed ask history, stored separately from the business DB."""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any


class HistoryStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=3.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ask_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        question TEXT NOT NULL,
                        status TEXT NOT NULL,
                        provider_id TEXT NOT NULL,
                        provider_kind TEXT NOT NULL,
                        provider_is_llm INTEGER NOT NULL,
                        attempts INTEGER NOT NULL,
                        latency_ms REAL NOT NULL,
                        sql TEXT,
                        explanation TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        error TEXT,
                        trace_json TEXT NOT NULL,
                        result_json TEXT
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_ask_history_created ON ask_history(created_at)"
                )
        finally:
            conn.close()

    def add(self, outcome: dict[str, Any]) -> int:
        provider = outcome.get("provider") or {}
        created_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        conn = self._connect()
        try:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO ask_history (
                        created_at, question, status, provider_id, provider_kind,
                        provider_is_llm, attempts, latency_ms, sql, explanation,
                        summary, error, trace_json, result_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        created_at,
                        outcome["question"],
                        outcome["status"],
                        provider.get("id", "unknown"),
                        provider.get("kind", "unknown"),
                        1 if provider.get("is_llm") else 0,
                        int(outcome.get("attempts", 0)),
                        float(outcome.get("elapsed_ms", 0.0)),
                        outcome.get("sql"),
                        outcome.get("explanation") or "",
                        outcome.get("summary") or "",
                        outcome.get("error"),
                        json.dumps(outcome.get("trace") or [], ensure_ascii=False),
                        json.dumps(outcome.get("result"), ensure_ascii=False)
                        if outcome.get("result") is not None
                        else None,
                    ),
                )
                return int(cursor.lastrowid)
        finally:
            conn.close()

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 100))
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM ask_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        finally:
            conn.close()
        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "id": row["id"],
                    "created_at": row["created_at"],
                    "question": row["question"],
                    "status": row["status"],
                    "provider": {
                        "id": row["provider_id"],
                        "kind": row["provider_kind"],
                        "is_llm": bool(row["provider_is_llm"]),
                    },
                    "attempts": row["attempts"],
                    "latency_ms": row["latency_ms"],
                    "sql": row["sql"],
                    "explanation": row["explanation"],
                    "summary": row["summary"],
                    "error": row["error"],
                    "trace": json.loads(row["trace_json"] or "[]"),
                    "result": json.loads(row["result_json"]) if row["result_json"] else None,
                }
            )
        return result

    def count(self) -> int:
        conn = self._connect()
        try:
            return int(conn.execute("SELECT COUNT(*) FROM ask_history").fetchone()[0])
        finally:
            conn.close()

    def clear(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM ask_history")
        finally:
            conn.close()
