"""LLMClient protocol and the OpenAI-compatible implementation (ADR-002)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Protocol, cast

import httpx2
import openai
from openai.types.chat import ChatCompletion, ChatCompletionChunk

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

    def complete_streaming(
        self,
        messages: list[Message],
        tools: list[ToolSchema],
        on_first: Callable[[], None],
    ) -> Completion:
        """Like ``complete``, but streamed: ``on_first`` is called as soon as the model
        starts answering, so a router can tell a slow model from a dead one (ADR-021)."""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [_to_wire(m) for m in messages],
            "temperature": 0.2,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = [_tool_wire(t) for t in tools]
            kwargs["tool_choice"] = "auto"
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        started = False
        try:
            stream = cast(
                "openai.Stream[ChatCompletionChunk]", self._client.chat.completions.create(**kwargs)
            )
            for chunk in stream:
                if not started:
                    started = True
                    on_first()
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    text.append(delta.content)
                for tc in delta.tool_calls or []:
                    slot = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    if tc.id:
                        slot["id"] = tc.id
                    if tc.function is not None and tc.function.name:
                        slot["name"] += tc.function.name
                    if tc.function is not None and tc.function.arguments:
                        slot["args"] += tc.function.arguments
        except openai.APIError as exc:
            raise ProviderError(f"{self.provider}:{self.model} failed: {exc}") from exc
        if not started:
            raise ProviderError(f"{self.provider}:{self.model} returned nothing")
        tool_calls = [
            ToolCall(id=c["id"] or f"call_{i}", name=c["name"], arguments=c["args"] or "{}")
            for i, c in sorted(calls.items())
            if c["name"]
        ]
        return Completion(
            message=Message(role="assistant", content="".join(text), tool_calls=tool_calls),
            provider=self.provider,
            model=self.model,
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
