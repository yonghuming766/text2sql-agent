"""Provider protocol and shared generation value object."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SQLGeneration:
    sql: str | None
    template: str | None = None
    description: str | None = None
    raw: str | None = None
    error: str | None = None


class SQLProvider(ABC):
    """A SQL generator.  It may be deterministic rules or an actual LLM."""

    provider_id: str = "base"
    kind: str = "base"
    display_name: str = "base"
    is_llm: bool = False
    model: str | None = None

    @abstractmethod
    def generate(self, question: str, feedback: str | None = None) -> SQLGeneration:
        """Return SQL for ``question``; ``feedback`` carries the previous failure."""

    def public_info(self) -> dict[str, Any]:
        return {
            "id": self.provider_id,
            "kind": self.kind,
            "display_name": self.display_name,
            "is_llm": self.is_llm,
            "model": self.model,
        }
