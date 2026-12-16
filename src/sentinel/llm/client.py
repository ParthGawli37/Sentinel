"""LLMClient protocol and the OpenAI-compatible implementation (ADR-002)."""

from __future__ import annotations

import json
from typing import Any, Protocol, cast

import httpx2
import openai
from openai.types.chat import ChatCompletion

from sentinel.core.errors import ProviderError
from sentinel.llm.types import Completion, Message, ToolCall, ToolSchema, Usage


class LLMClient(Protocol):
    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion: ...


def _to_wire(m: Message) -> dict[str, Any]:
    out: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls:
        out["tool_calls"] = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
            for c in m.tool_calls
        ]
    if m.tool_call_id:
        out["tool_call_id"] = m.tool_call_id
    return out


def _tool_wire(t: ToolSchema) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
    }


class OpenAICompatClient:
    """Chat completions against any OpenAI-compatible endpoint."""

    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        max_retries: int = 2,
        http_client: httpx2.Client | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._client = openai.OpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
        )

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [_to_wire(m) for m in messages],
            "temperature": 0.2,
        }
        if tools:
            kwargs["tools"] = [_tool_wire(t) for t in tools]
            kwargs["tool_choice"] = "auto"
        try:
            resp = cast(ChatCompletion, self._client.chat.completions.create(**kwargs))
        except openai.APIError as exc:
            raise ProviderError(f"{self.provider}:{self.model} failed: {exc}") from exc
        if not resp.choices:
            raise ProviderError(f"{self.provider}:{self.model} returned no choices")
        msg = resp.choices[0].message
        calls = [
            ToolCall(id=c.id, name=c.function.name, arguments=c.function.arguments or "{}")
            for c in (msg.tool_calls or [])
            if c.type == "function"
        ]
        usage = Usage(
            input_tokens=resp.usage.prompt_tokens if resp.usage else 0,
            output_tokens=resp.usage.completion_tokens if resp.usage else 0,
        )
        return Completion(
            message=Message(role="assistant", content=msg.content or "", tool_calls=calls),
            provider=self.provider,
            model=self.model,
            usage=usage,
        )

    def list_models(self) -> list[str]:
        try:
            return sorted(m.id for m in self._client.models.list())
        except openai.APIError as exc:
            raise ProviderError(f"{self.provider}: could not list models: {exc}") from exc


def parse_arguments(raw: str) -> dict[str, Any]:
    """Decode tool-call arguments; models sometimes send empty or invalid JSON."""
    if not raw.strip():
        return {}
    value: object = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("tool arguments must be a JSON object")
    return cast(dict[str, Any], value)
