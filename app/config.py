"""Environment-driven settings.  Secrets are read from the environment only."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"环境变量 {name} 必须是整数") from exc
    if value < minimum:
        raise ValueError(f"环境变量 {name} 必须不小于 {minimum}")
    return value


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"环境变量 {name} 必须是数字") from exc
    if value <= 0:
        raise ValueError(f"环境变量 {name} 必须大于 0")
    return value


def _path_from_env(name: str, default: Path, root: Path) -> Path:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    candidate = Path(raw.strip()).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    return candidate.resolve()


@dataclass(frozen=True)
class Settings:
    project_root: Path = PROJECT_ROOT
    db_path: Path = PROJECT_ROOT / "data" / "campus_store.db"
    history_db_path: Path = PROJECT_ROOT / "data" / "history.db"
    evidence_dir: Path = PROJECT_ROOT / "evidence"
    benchmark_path: Path = PROJECT_ROOT / "benchmark" / "questions.json"
    provider: str = "auto"
    query_timeout_ms: int = 2000
    max_rows: int = 200
    max_retries: int = 2
    max_question_chars: int = 500
    sql_max_chars: int = 12000
    openai_base_url: str = ""
    openai_model: str = ""
    openai_api_key: str = field(default="", repr=False)
    openai_timeout_seconds: float = 30.0

    @property
    def static_dir(self) -> Path:
        return self.project_root / "app" / "static"

    @classmethod
    def from_env(cls) -> "Settings":
        root = PROJECT_ROOT
        return cls(
            project_root=root,
            db_path=_path_from_env("T2S_DB_PATH", root / "data" / "campus_store.db", root),
            history_db_path=_path_from_env("T2S_HISTORY_DB", root / "data" / "history.db", root),
            evidence_dir=_path_from_env("T2S_EVIDENCE_DIR", root / "evidence", root),
            benchmark_path=_path_from_env(
                "T2S_BENCHMARK_PATH", root / "benchmark" / "questions.json", root
            ),
            provider=(os.getenv("T2S_PROVIDER") or "auto").strip().lower(),
            query_timeout_ms=_env_int("T2S_QUERY_TIMEOUT_MS", 2000),
            max_rows=_env_int("T2S_MAX_ROWS", 200),
            # The agent contract caps error-feedback retries at two.
            max_retries=min(2, _env_int("T2S_MAX_RETRIES", 2, minimum=0)),
            max_question_chars=_env_int("T2S_MAX_QUESTION_CHARS", 500),
            sql_max_chars=_env_int("T2S_SQL_MAX_CHARS", 12000),
            openai_base_url=(os.getenv("T2S_LLM_BASE_URL") or "").strip(),
            openai_model=(os.getenv("T2S_LLM_MODEL") or "").strip(),
            openai_api_key=(os.getenv("T2S_LLM_API_KEY") or "").strip(),
            openai_timeout_seconds=_env_float("T2S_LLM_TIMEOUT_SECONDS", 30.0),
        )
