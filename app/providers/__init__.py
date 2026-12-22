"""Provider implementations and selection helpers."""

from __future__ import annotations

from ..config import Settings
from ..errors import ProviderSelectionError, ProviderUnavailableError
from .base import SQLGeneration, SQLProvider
from .offline_rules import OfflineRuleProvider
from .openai_compat import OpenAICompatibleProvider, missing_openai_env

OFFLINE_PROVIDER_ID = "offline_rules"
OPENAI_PROVIDER_ID = "openai_compatible"
PROVIDER_CHOICES = ("auto", OFFLINE_PROVIDER_ID, OPENAI_PROVIDER_ID)

# Convenient aliases accepted from API clients / environment variables.
_ALIASES = {
    "offline": OFFLINE_PROVIDER_ID,
    "rule": OFFLINE_PROVIDER_ID,
    "rules": OFFLINE_PROVIDER_ID,
    "offline_rule_based": OFFLINE_PROVIDER_ID,
    "openai": OPENAI_PROVIDER_ID,
    "llm": OPENAI_PROVIDER_ID,
    "openai-compatible": OPENAI_PROVIDER_ID,
}


def normalize_provider_name(name: str) -> str:
    value = (name or "").strip().lower()
    if value in PROVIDER_CHOICES:
        return value
    if value in _ALIASES:
        return _ALIASES[value]
    raise ProviderSelectionError(
        f"未知的 provider：{name!r}；可选值为 auto、{OFFLINE_PROVIDER_ID}、{OPENAI_PROVIDER_ID}"
    )


def openai_configured(settings: Settings) -> bool:
    return not missing_openai_env(settings)


def default_provider_id(settings: Settings) -> str:
    """Resolve T2S_PROVIDER=auto to the offline provider unless LLM is configured."""
    requested = normalize_provider_name(settings.provider)
    if requested != "auto":
        return requested
    return OPENAI_PROVIDER_ID if openai_configured(settings) else OFFLINE_PROVIDER_ID


def build_provider(name: str, settings: Settings) -> SQLProvider:
    """Construct the requested provider; never silently fall back from an explicit LLM request."""
    resolved = default_provider_id(settings) if normalize_provider_name(name) == "auto" else normalize_provider_name(name)
    if resolved == OFFLINE_PROVIDER_ID:
        return OfflineRuleProvider()
    if not openai_configured(settings):
        missing = ", ".join(missing_openai_env(settings))
        raise ProviderUnavailableError(
            "OpenAI-compatible provider 尚未配置，缺少环境变量：" + missing
        )
    return OpenAICompatibleProvider(settings)


__all__ = [
    "OFFLINE_PROVIDER_ID",
    "OPENAI_PROVIDER_ID",
    "PROVIDER_CHOICES",
    "OpenAICompatibleProvider",
    "OfflineRuleProvider",
    "SQLGeneration",
    "SQLProvider",
    "build_provider",
    "default_provider_id",
    "normalize_provider_name",
    "openai_configured",
]
