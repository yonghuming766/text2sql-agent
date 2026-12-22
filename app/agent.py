"""Guard -> execute -> error-feedback retry loop shared by every provider."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

from .errors import (
    InvalidQuestionError,
    ProviderError,
    QueryExecutionError,
    QueryRejectedError,
    QueryTimeoutError,
    SQLGuardError,
)
from .executor import ReadOnlyExecutor
from .providers.base import SQLProvider
from .sql_guard import guard_sql
from .summary import default_explanation, summarize_failure, summarize_success


@dataclass
class TraceEntry:
    attempt: int
    sql: str | None
    status: str
    latency_ms: float
    error: str | None
    provider: str
    template: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AgentOutcome:
    question: str
    status: str
    provider: dict[str, Any]
    attempts: int
    max_retries: int
    sql: str | None
    result: dict[str, Any] | None
    summary: str
    explanation: str
    trace: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    elapsed_ms: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ok"] = self.ok
        return data


def _feedback(sql: str | None, status: str, error: str | None) -> str:
    parts: list[str] = []
    if sql:
        parts.append("上一次生成的 SQL：\n" + sql[:1800])
    parts.append(f"失败状态：{status}")
    parts.append(f"错误信息：{error or '未知错误'}")
    parts.append("请修正 SQL，只返回一条可执行的 SQLite 只读 SELECT 或 WITH ... SELECT 查询。")
    return "\n".join(parts)[:2400]


class Text2SQLAgent:
    """Provider-agnostic agent loop.

    Each attempt: provider generation -> static guard -> read-only execution.
    If an attempt fails, the real error is fed back to the provider and the
    loop retries at most ``max_retries`` times (0..2; default 2).
    """

    def __init__(
        self,
        provider: SQLProvider,
        executor: ReadOnlyExecutor,
        *,
        max_retries: int = 2,
        max_question_chars: int = 500,
        sql_max_chars: int = 12000,
    ) -> None:
        if not 0 <= max_retries <= 2:
            raise ValueError("max_retries must be between 0 and 2")
        self.provider = provider
        self.executor = executor
        self.max_retries = max_retries
        self.max_question_chars = max_question_chars
        self.sql_max_chars = sql_max_chars

    def ask(self, question: str) -> AgentOutcome:
        if not isinstance(question, str) or not question.strip():
            raise InvalidQuestionError("问题不能为空")
        cleaned = question.strip()
        if len(cleaned) > self.max_question_chars:
            raise InvalidQuestionError(
                f"问题长度 {len(cleaned)} 超过上限 {self.max_question_chars} 个字符"
            )

        started = time.perf_counter()
        trace: list[TraceEntry] = []
        feedback: str | None = None
        final_status = "failed"
        final_sql: str | None = None
        final_error: str | None = None
        final_result: dict[str, Any] | None = None
        provider_description: str | None = None
        max_attempts = 1 + self.max_retries

        for attempt in range(1, max_attempts + 1):
            attempt_started = time.perf_counter()
            sql: str | None = None
            template: str | None = None
            status: str
            error: str | None = None

            try:
                generation = self.provider.generate(cleaned, feedback=feedback)
            except ProviderError as exc:
                status = "provider_error"
                error = str(exc)
            else:
                sql = generation.sql.strip() if generation.sql else None
                template = generation.template
                if generation.description:
                    provider_description = generation.description
                if not sql or not sql.strip():
                    status = "invalid_generation"
                    error = generation.error or "provider 未返回 SQL"
                else:
                    try:
                        guard_sql(sql, max_length=self.sql_max_chars)
                    except SQLGuardError as exc:
                        status = "guard_rejected"
                        error = str(exc)
                    else:
                        try:
                            query_result = self.executor.execute(sql)
                        except QueryRejectedError as exc:
                            status = "guard_rejected"
                            error = str(exc)
                        except QueryTimeoutError as exc:
                            status = "timeout"
                            error = str(exc)
                        except QueryExecutionError as exc:
                            status = "execution_error"
                            error = str(exc)
                        else:
                            latency = round((time.perf_counter() - attempt_started) * 1000.0, 3)
                            trace.append(
                                TraceEntry(
                                    attempt=attempt,
                                    sql=sql,
                                    status="ok",
                                    latency_ms=latency,
                                    error=None,
                                    provider=self.provider.provider_id,
                                    template=template,
                                )
                            )
                            final_status = "ok"
                            final_sql = sql
                            final_error = None
                            final_result = query_result.to_dict()
                            break

            latency = round((time.perf_counter() - attempt_started) * 1000.0, 3)
            trace.append(
                TraceEntry(
                    attempt=attempt,
                    sql=sql,
                    status=status,
                    latency_ms=latency,
                    error=error,
                    provider=self.provider.provider_id,
                    template=template,
                )
            )
            final_status = status
            final_sql = sql
            final_error = error
            feedback = _feedback(sql, status, error)

        attempts = len(trace)
        if final_status == "ok" and final_result is not None:
            summary = summarize_success(final_result)
        else:
            summary = summarize_failure(final_status, final_error, attempts)
        explanation = provider_description or default_explanation(self.provider.is_llm)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)
        return AgentOutcome(
            question=cleaned,
            status=final_status,
            provider=self.provider.public_info(),
            attempts=attempts,
            max_retries=self.max_retries,
            sql=final_sql,
            result=final_result,
            summary=summary,
            explanation=explanation,
            trace=[entry.to_dict() for entry in trace],
            error=None if final_status == "ok" else final_error,
            elapsed_ms=elapsed_ms,
        )
