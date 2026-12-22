"""Shared helpers for the stdlib unittest suite (no pytest, no network)."""

from __future__ import annotations

import sys
import os
import shutil
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.providers.base import SQLGeneration, SQLProvider  # noqa: E402

TMP_BASE = ROOT / ".test_tmp"
TMP_BASE.mkdir(parents=True, exist_ok=True)


class TempDir:
    """Workspace-local scratch dir created with os.makedirs (sandbox friendly).

    tempfile.mkdtemp applies a restrictive DACL on this Windows sandbox which
    makes the directory unreadable to the test process, so we create the
    directory ourselves and remove it with shutil.rmtree.
    """

    def __init__(self, prefix: str) -> None:
        self.name = str(TMP_BASE / (prefix + uuid.uuid4().hex[:10]))
        os.makedirs(self.name, exist_ok=False)

    def cleanup(self) -> None:
        # On Windows an unclosed SQLite handle makes rmtree fail with WinError 32.
        # All production/test connections are closed explicitly; retry briefly as
        # a belt-and-braces measure for filesystem latency.
        for _ in range(10):
            shutil.rmtree(self.name, ignore_errors=True)
            if not os.path.exists(self.name):
                return
            time.sleep(0.05)


def temp_dir(prefix: str) -> TempDir:
    """Temporary directory inside the workspace."""
    return TempDir(prefix)


def make_settings(tmp_path: Path, db_path: Path | None = None, **overrides: Any) -> Settings:
    base = Settings(
        project_root=ROOT,
        db_path=Path(db_path) if db_path is not None else Path(tmp_path) / "campus_store.db",
        history_db_path=Path(tmp_path) / "history.db",
        evidence_dir=Path(tmp_path) / "evidence",
        benchmark_path=ROOT / "benchmark" / "questions.json",
        provider="auto",
        query_timeout_ms=2000,
        max_rows=200,
        max_retries=2,
        max_question_chars=500,
        sql_max_chars=12000,
        openai_base_url="",
        openai_model="",
        openai_api_key="",
        openai_timeout_seconds=5.0,
    )
    return replace(base, **overrides)


class ScriptedProvider(SQLProvider):
    """Test double: returns pre-scripted generations.

    It is deliberately named and labelled as a scripted test double.  It is
    neither an LLM nor the offline rule provider, and is never used for the
    benchmark evidence.
    """

    provider_id = "scripted_test_double"
    kind = "scripted_test_double"
    display_name = "Scripted test double (not an LLM)"
    is_llm = False

    def __init__(self, steps: list[Any]) -> None:
        self.steps = list(steps)
        self.calls = 0
        self.questions: list[str] = []
        self.feedback: list[str | None] = []

    def generate(self, question: str, feedback: str | None = None) -> SQLGeneration:
        self.questions.append(question)
        self.feedback.append(feedback)
        index = self.calls
        self.calls += 1
        if not self.steps:
            return SQLGeneration(sql=None, error="no scripted step")
        step = self.steps[min(index, len(self.steps) - 1)]
        if isinstance(step, Exception):
            raise step
        if callable(step):
            return step(question, feedback)
        return step


def scripted_sql(sql: str | None, template: str = "scripted") -> SQLGeneration:
    return SQLGeneration(
        sql=sql,
        template=template,
        description="scripted test double 生成的 SQL（仅测试用）。",
    )
