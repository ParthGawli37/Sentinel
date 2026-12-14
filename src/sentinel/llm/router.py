"""Role-based fallback across provider/model routes (blueprint section 4.4)."""

from __future__ import annotations

from collections.abc import Callable

from sentinel.core.errors import ProviderError
from sentinel.llm.client import LLMClient
from sentinel.llm.types import Completion, Message, ToolSchema

FallbackHook = Callable[[str, str], None]


class Router:
    """Tries each client in order; moves down the chain on a provider error."""

    def __init__(
        self,
        chain: list[tuple[str, LLMClient]],
        on_fallback: FallbackHook | None = None,
    ) -> None:
        if not chain:
            raise ValueError("a router needs at least one route")
        self._chain = chain
        self._on_fallback = on_fallback

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
        errors: list[str] = []
        for i, (label, client) in enumerate(self._chain):
            try:
                return client.complete(messages, tools)
            except ProviderError as exc:
                errors.append(str(exc))
                if self._on_fallback and i + 1 < len(self._chain):
                    self._on_fallback(label, self._chain[i + 1][0])
        raise ProviderError("every model route failed: " + " | ".join(errors))
