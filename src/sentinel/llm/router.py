"""Role-based fallback across provider/model routes (blueprint section 4.4)."""

from __future__ import annotations

import time
from collections.abc import Callable

from sentinel.core.errors import ProviderError
from sentinel.llm.client import LLMClient
from sentinel.llm.types import Completion, Message, ToolSchema

FallbackHook = Callable[[str, str], None]

DOWN_SECONDS = 120.0  # a route that failed is tried last for this long


class Router:
    """Tries each client in order and moves down the chain on a provider error.

    A route that failed is put last for ``down_seconds``, so a long task does not wait
    for a dead primary on every step; a new router (the next chat message) tries the
    primary first again. ``answered`` is the route that gave the last answer."""

    def __init__(
        self,
        chain: list[tuple[str, LLMClient]],
        on_fallback: FallbackHook | None = None,
        *,
        on_backup: Callable[[str, str], None] | None = None,
        down_seconds: float = DOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not chain:
            raise ValueError("a router needs at least one route")
        self._chain = chain
        self._on_fallback = on_fallback
        self._on_backup = on_backup  # (primary, the backup that answered)
        self._down_seconds = down_seconds
        self._clock = clock
        self._down: dict[str, float] = {}
        self.answered = ""

    @property
    def labels(self) -> list[str]:
        return [label for label, _ in self._chain]

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
        now = self._clock()
        up = [r for r in self._chain if self._down.get(r[0], 0.0) <= now]
        order = up + [r for r in self._chain if r not in up]
        errors: list[str] = []
        for i, (label, client) in enumerate(order):
            try:
                result = client.complete(messages, tools)
            except ProviderError as exc:
                errors.append(str(exc))
                self._down[label] = self._clock() + self._down_seconds
                if self._on_fallback and i + 1 < len(order):
                    self._on_fallback(label, order[i + 1][0])
                continue
            self._down.pop(label, None)
            if label != self._chain[0][0] and self._on_backup and self.answered != label:
                self._on_backup(self._chain[0][0], label)
            self.answered = label
            return result
        raise ProviderError("every model route failed: " + " | ".join(errors))
