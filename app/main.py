"""FastAPI application: /, /health, /ask, /history, /eval."""

from __future__ import annotations

import datetime as dt
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .agent import Text2SQLAgent
from .config import Settings
from .errors import (
    InvalidQuestionError,
    ProviderSelectionError,
    ProviderUnavailableError,
    Text2SQLError,
)
from .evaluation import _display_path, _table_counts, load_benchmark, run_evaluation
from .executor import ReadOnlyExecutor
from .history import HistoryStore
from .providers import (
    OFFLINE_PROVIDER_ID,
    OPENAI_PROVIDER_ID,
    build_provider,
    default_provider_id,
    normalize_provider_name,
    openai_configured,
)
from .providers.offline_rules import OfflineRuleProvider
from .providers.openai_compat import missing_openai_env
from .schema import ALLOWED_TABLES

logger = logging.getLogger("text2sql_agent")


class AskRequest(BaseModel):
    question: str = Field(..., description="中文自然语言问题")
    provider: str = Field(
        "auto",
        description="auto | offline_rules | openai_compatible（兼容 offline/openai/llm 别名）",
    )


class EvalRequest(BaseModel):
    provider: str = Field("offline_rules", description="参与评测的 provider")
    repetitions: int = Field(1, ge=1, le=10, description="每题重复次数")


def _provider_unavailable(exc: Text2SQLError, settings: Settings) -> HTTPException:
    detail: dict[str, Any] = {"code": exc.code, "message": exc.message}
    if isinstance(exc, ProviderUnavailableError):
        detail["missing_env"] = missing_openai_env(settings)
    return HTTPException(status_code=503 if isinstance(exc, ProviderUnavailableError) else 400, detail=detail)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if settings.history_db_path.resolve() == settings.db_path.resolve():
        raise ValueError("T2S_HISTORY_DB 不能与 T2S_DB_PATH 指向同一个文件")

    app = FastAPI(
        title="Campus Retail Text-to-SQL Agent",
        version=__version__,
        description=(
            "可审计的校园零售 Text-to-SQL 数据分析 Agent。默认 offline_rules 是确定式规则/模板 provider，"
            "不是 LLM；真实 LLM 仅在配置 OpenAI-compatible 环境变量后启用。"
        ),
        docs_url=None,  # Swagger UI would load CDN assets; keep the app fully offline.
        redoc_url=None,
        openapi_url="/openapi.json",
    )
    app.state.settings = settings
    app.state.history = HistoryStore(settings.history_db_path)
    if settings.static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")

    def _executor() -> ReadOnlyExecutor:
        return ReadOnlyExecutor(
            settings.db_path,
            max_rows=settings.max_rows,
            timeout_ms=settings.query_timeout_ms,
        )

    def _health_payload() -> dict[str, Any]:
        db_exists = settings.db_path.is_file()
        db_info: dict[str, Any] = {
            "exists": db_exists,
            "path": _display_path(settings.db_path, settings.project_root),
            "size_bytes": settings.db_path.stat().st_size if db_exists else None,
            "tables": sorted(ALLOWED_TABLES),
        }
        if db_exists:
            try:
                db_info["table_counts"] = _table_counts(settings.db_path)
                db_info["read_only_probe"] = _executor().execute("SELECT 1 AS ok").rows == [[1]]
            except Exception as exc:  # noqa: BLE001
                db_info["error"] = f"{type(exc).__name__}: {exc}"
        try:
            resolved_default = default_provider_id(settings)
        except ProviderSelectionError:
            resolved_default = OFFLINE_PROVIDER_ID
        offline = OfflineRuleProvider()
        providers = {
            "default": resolved_default,
            "offline_rules": {
                "available": True,
                "kind": offline.kind,
                "display_name": offline.display_name,
                "is_llm": False,
                "template_count": offline.template_count,
            },
            "openai_compatible": {
                "available": openai_configured(settings),
                "kind": "openai_compatible_llm",
                "display_name": "OpenAI-compatible LLM provider",
                "is_llm": True,
                "model": settings.openai_model or None,
                "missing_env": missing_openai_env(settings),
            },
        }
        benchmark_count: int | None = None
        try:
            benchmark_count = len(load_benchmark(settings.benchmark_path)["questions"])
        except Exception:  # noqa: BLE001
            pass
        report_path = settings.evidence_dir / "eval_report.json"
        report_available = report_path.is_file()
        status = "ok" if db_exists else "degraded"
        if db_exists and not db_info.get("read_only_probe", False):
            status = "degraded"
        return {
            "status": status,
            "service": "text2sql-agent",
            "version": __version__,
            "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "db": db_info,
            "providers": providers,
            "limits": {
                "query_timeout_ms": settings.query_timeout_ms,
                "max_rows": settings.max_rows,
                "max_retries": settings.max_retries,
                "max_question_chars": settings.max_question_chars,
                "sql_max_chars": settings.sql_max_chars,
            },
            "benchmark": {
                "path": _display_path(settings.benchmark_path, settings.project_root),
                "question_count": benchmark_count,
                "label": "synthetic/self-contained",
            },
            "evidence": {
                "eval_report_available": report_available,
                "eval_report_path": _display_path(report_path, settings.project_root),
            },
            "history_count": app.state.history.count(),
        }

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        index_path = settings.static_dir / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail="前端文件不存在")
        return FileResponse(index_path, media_type="text/html; charset=utf-8")

    @app.get("/health")
    def health() -> dict[str, Any]:
        return _health_payload()

    @app.post("/ask")
    def ask(request: AskRequest) -> dict[str, Any]:
        try:
            provider = build_provider(request.provider, settings)
        except Text2SQLError as exc:
            raise _provider_unavailable(exc, settings) from exc
        agent = Text2SQLAgent(
            provider,
            _executor(),
            max_retries=settings.max_retries,
            max_question_chars=settings.max_question_chars,
            sql_max_chars=settings.sql_max_chars,
        )
        try:
            outcome = agent.ask(request.question)
        except InvalidQuestionError as exc:
            raise HTTPException(
                status_code=422, detail={"code": exc.code, "message": exc.message}
            ) from exc
        payload = outcome.to_dict()
        try:
            history_id = app.state.history.add(payload)
        except (sqlite3.Error, OSError):
            logger.exception("failed to persist ask history")
            history_id = None
        payload["history_id"] = history_id
        return payload

    @app.get("/history")
    def history(limit: int = Query(20, ge=1, le=100)) -> dict[str, Any]:
        items = app.state.history.list(limit=limit)
        return {"total": app.state.history.count(), "limit": limit, "items": items}

    def _read_report() -> dict[str, Any]:
        report_path = settings.evidence_dir / "eval_report.json"
        display = _display_path(report_path, settings.project_root)
        if not report_path.is_file():
            return {
                "available": False,
                "report_path": display,
                "message": "尚未归档评测报告，请先运行 scripts/run_eval.py",
                "report": None,
            }
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise HTTPException(
                status_code=500,
                detail={"code": "invalid_report", "message": f"评测报告无法读取：{exc}"},
            ) from exc
        return {"available": True, "report_path": display, "report": report}

    @app.get("/eval")
    def read_eval() -> dict[str, Any]:
        return _read_report()

    @app.post("/eval")
    def run_eval(request: EvalRequest) -> dict[str, Any]:
        try:
            provider_name = normalize_provider_name(request.provider)
            if provider_name == "auto":
                provider_name = default_provider_id(settings)
        except ProviderSelectionError as exc:
            raise _provider_unavailable(exc, settings) from exc
        try:
            report = run_evaluation(
                settings,
                provider_name=provider_name,
                repetitions=request.repetitions,
                include_safety=True,
                warmup=True,
            )
        except ProviderUnavailableError as exc:
            raise _provider_unavailable(exc, settings) from exc
        except ProviderSelectionError as exc:
            raise _provider_unavailable(exc, settings) from exc
        except FileNotFoundError as exc:
            raise HTTPException(
                status_code=500, detail={"code": "benchmark_missing", "message": str(exc)}
            ) from exc
        return {
            "available": True,
            "persisted": False,
            "report_path": None,
            "message": "即时运行结果，不覆盖 evidence/ 中的归档报告；归档请运行 scripts/run_eval.py。",
            "report": report,
        }

    return app


app = create_app()
