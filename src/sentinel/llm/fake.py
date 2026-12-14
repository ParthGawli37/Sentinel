"""A scripted LLM for tests and offline demos. No network."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from sentinel.llm.types import Completion, Message, ToolCall, ToolSchema


def call(name: str, **arguments: Any) -> ToolCall:
    """Build a tool call for a scripted reply."""
    return ToolCall(id=f"call_{name}", name=name, arguments=json.dumps(arguments))


class FakeLLM:
    """Returns scripted replies in order and records what it was sent."""

    def __init__(self, replies: Sequence[str | ToolCall | list[ToolCall]]) -> None:
        self._replies = list(replies)
        self.requests: list[list[Message]] = []

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
        self.requests.append(list(messages))
        reply = self._replies.pop(0) if self._replies else "done"
        if isinstance(reply, str):
            msg = Message(role="assistant", content=reply)
        elif isinstance(reply, ToolCall):
            msg = Message(role="assistant", tool_calls=[reply])
        else:
            msg = Message(role="assistant", tool_calls=reply)
        return Completion(message=msg, provider="fake", model="fake")
