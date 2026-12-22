"""Deterministic Chinese summaries for query results and failures.

No language model is involved here.  The summary only formats the rows that
were actually returned (or the real error) so that it is reproducible offline.
"""

from __future__ import annotations

from typing import Any


def _short(value: Any, limit: int = 48) -> str:
    if value is None:
        return "NULL"
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def summarize_success(result: dict[str, Any]) -> str:
    columns = result.get("columns") or []
    rows = result.get("rows") or []
    row_count = int(result.get("row_count", len(rows)))
    text = f"查询成功，返回 {row_count} 行。"
    if result.get("truncated"):
        text += "结果行数超过上限，已截断到最大返回行数。"
    if not rows:
        return text + "结果为空（没有满足条件的数据）。"
    if not columns:
        return text
    shown = list(zip(columns, rows[0]))[:6]
    preview = "，".join(f"{name}={_short(value)}" for name, value in shown)
    if len(columns) > 6:
        preview += "，…"
    if row_count > 1:
        text += f"首行：{preview}。"
    else:
        text += f"结果：{preview}。"
    return text


_FAILURE_PREFIX = {
    "guard_rejected": "SQL 未通过安全校验，已被拦截",
    "timeout": "查询超时，已中止",
    "execution_error": "SQL 执行失败",
    "provider_error": "SQL 生成失败",
    "invalid_generation": "未能生成有效 SQL",
    "provider_unavailable": "所选 provider 不可用",
}


def summarize_failure(status: str, error: str | None, attempts: int) -> str:
    prefix = _FAILURE_PREFIX.get(status, "查询失败")
    detail = f"：{error}" if error else "。"
    text = prefix + detail
    if not text.endswith(("。", ".", "！", "!")):
        text += "。"
    if attempts > 0:
        text += f"共尝试 {attempts} 次（含 {max(0, attempts - 1)} 次重试）。"
    return text


def default_explanation(is_llm: bool) -> str:
    if is_llm:
        return (
            "由 OpenAI-compatible 模型根据 schema 生成候选 SQL，再经静态校验与只读执行闭环；"
            "这里的摘要只是对真实结果/错误的确定性格式化，不是模型生成的分析。"
        )
    return (
        "由离线规则/模板 provider 匹配问题并生成候选 SQL（不是 LLM），"
        "再经静态校验与只读执行闭环；摘要由返回结果确定性生成。"
    )
