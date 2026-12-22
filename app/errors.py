"""Shared exception types with stable, trace-friendly codes."""

from __future__ import annotations


class Text2SQLError(Exception):
    """Base exception.  ``str(exc)`` is ``[code] message``."""

    code = "error"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code

    def __str__(self) -> str:
        return f"[{self.code}] {self.message}"


class SQLGuardError(Text2SQLError):
    """The static SQL guard rejected the statement before execution."""

    code = "guard_rejected"


class QueryExecutionError(Text2SQLError):
    """The database could not execute the statement."""

    code = "execution_error"


class QueryRejectedError(QueryExecutionError):
    """SQLite's authorizer denied an operation at runtime."""

    code = "guard_rejected"


class QueryTimeoutError(QueryExecutionError):
    """The query exceeded its execution deadline."""

    code = "timeout"


class ProviderError(Text2SQLError):
    """A provider could not produce SQL (network, HTTP, malformed response...)."""

    code = "provider_error"


class ProviderUnavailableError(Text2SQLError):
    """The requested provider is not configured or not usable."""

    code = "provider_unavailable"


class ProviderSelectionError(Text2SQLError):
    """The requested provider name is unknown."""

    code = "invalid_provider"


class InvalidQuestionError(Text2SQLError):
    """The user question is empty or exceeds the configured length limit."""

    code = "invalid_question"
