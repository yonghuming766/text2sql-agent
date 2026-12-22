"""OpenAI-compatible ``/chat/completions`` provider implemented with httpx.

No real LLM call is made during tests or evaluation in this repository: there is
no API key in the build environment.  Behaviour is tested against an in-process
httpx MockTransport instead.
"""

from __future__ import annotations

import re

import httpx

from ..config import Settings
from ..errors import ProviderError
from ..schema import SCHEMA_DOC
from .base import SQLGeneration, SQLProvider

SYSTEM_PROMPT = (
    "你是一个 Text-to-SQL 查询生成器。根据给定的 SQLite 数据库 schema 和用户问题，"
    "生成一条只读的分析 SQL。只输出 SQL 本身，不要解释，不要 Markdown 代码块。\n\n"
    + SCHEMA_DOC
)

_FENCED_BLOCK = re.compile(r"```(?:sqlite|sql)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def missing_openai_env(settings: Settings) -> list[str]:
    """Return the names (never values) of missing LLM settings."""
    missing: list[str] = []
    if not settings.openai_base_url.strip():
        missing.append("T2S_LLM_BASE_URL")
    if not settings.openai_api_key.strip():
        missing.append("T2S_LLM_API_KEY")
    if not settings.openai_model.strip():
        missing.append("T2S_LLM_MODEL")
    return missing


def extract_sql_from_text(content: str) -> str:
    """Extract SQL from a plain or fenced model response."""
    text = (content or "").strip()
    match = _FENCED_BLOCK.search(text)
    if match:
        text = match.group(1).strip()
    return text.strip()


class OpenAICompatibleProvider(SQLProvider):
    provider_id = "openai_compatible"
    kind = "openai_compatible_llm"
    display_name = "OpenAI-compatible LLM provider"
    is_llm = True

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        missing = missing_openai_env(settings)
        if missing:
            raise ValueError("LLM provider is not configured; missing: " + ", ".join(missing))
        self._base_url = settings.openai_base_url.strip().rstrip("/")
        self._api_key = settings.openai_api_key.strip()
        self._model = settings.openai_model.strip()
        self._timeout_seconds = settings.openai_timeout_seconds
        self._transport = transport
        self.model = self._model

    @property
    def endpoint(self) -> str:
        if self._base_url.endswith("/chat/completions"):
            return self._base_url
        return self._base_url + "/chat/completions"

    def _user_prompt(self, question: str, feedback: str | None) -> str:
        prompt = f"用户问题：{question}"
        if feedback:
            trimmed = feedback if len(feedback) <= 1800 else feedback[:1797] + "..."
            prompt += (
                "\n\n上一次尝试失败，下面是错误反馈。请修正 SQL 后重新只输出一条 SQL。\n"
                + trimmed
            )
        return prompt

    def build_payload(self, question: str, feedback: str | None = None) -> dict:
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": self._user_prompt(question, feedback)},
            ],
            "temperature": 0,
        }

    def generate(self, question: str, feedback: str | None = None) -> SQLGeneration:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(
                timeout=self._timeout_seconds, transport=self._transport
            ) as client:
                response = client.post(
                    self.endpoint, headers=headers, json=self.build_payload(question, feedback)
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"LLM 请求超时（{self._timeout_seconds}s）：{exc}") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"LLM 网络请求失败：{type(exc).__name__}: {exc}") from exc

        if response.status_code >= 400:
            body = " ".join(response.text[:300].split())
            raise ProviderError(
                f"LLM 接口返回 HTTP {response.status_code}：{body or response.reason_phrase}"
            )
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("LLM 响应不符合 chat/completions 结构，未找到 choices[0].message.content") from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderError("LLM 返回了空内容")

        sql = extract_sql_from_text(content)
        if not sql:
            raise ProviderError("LLM 返回内容中未提取到 SQL")
        return SQLGeneration(sql=sql, template="llm_chat_completion", description=None, raw=content)
