import json

import httpx2
import pytest

from sentinel.core.errors import ConfigError, ProviderError
from sentinel.llm import (
    FakeLLM,
    Message,
    ModelRoute,
    OpenAICompatClient,
    Router,
    ToolSchema,
    get_provider,
    resolve_key,
)
from sentinel.llm.client import parse_arguments
from sentinel.llm.fake import call

COMPLETION = {
    "id": "c1",
    "object": "chat.completion",
    "created": 0,
    "model": "m",
    "choices": [
        {
            "index": 0,
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "t1",
                        "type": "function",
                        "function": {"name": "http_get", "arguments": '{"url": "https://x"}'},
                    }
                ],
            },
        }
    ],
    "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
}


def _client(handler: object) -> OpenAICompatClient:
    return OpenAICompatClient(
        provider="nim",
        base_url="https://llm.test/v1",
        api_key="k",
        model="m",
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),  # type: ignore[arg-type]
    )


def test_openai_compat_client_round_trip() -> None:
    seen: list[dict[str, object]] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(req.content))
        return httpx2.Response(200, json=COMPLETION)

    tool = ToolSchema(name="http_get", description="d", parameters={"type": "object"})
    history = [
        Message(role="user", content="hi"),
        Message(role="assistant", tool_calls=[call("http_get", url="https://x")]),
        Message(role="tool", tool_call_id="call_http_get", content="ok"),
    ]
    out = _client(handler).complete(history, [tool])
    assert out.message.tool_calls[0].name == "http_get"
    assert out.usage.input_tokens == 11 and out.usage.output_tokens == 7
    sent = seen[0]
    assert sent["tools"] and sent["tool_choice"] == "auto"
    wire = sent["messages"]
    assert isinstance(wire, list) and wire[1]["tool_calls"][0]["function"]["name"] == "http_get"  # type: ignore[index]
    assert wire[2]["tool_call_id"] == "call_http_get"  # type: ignore[index]


def test_openai_compat_client_errors_become_provider_errors() -> None:
    def handler(_req: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, json={"error": {"message": "bad key"}})

    with pytest.raises(ProviderError):
        _client(handler).complete([Message(role="user", content="hi")], [])
    with pytest.raises(ProviderError):
        _client(handler).list_models()


def test_no_choices_and_list_models() -> None:
    def handler(req: httpx2.Request) -> httpx2.Response:
        if req.url.path.endswith("/models"):
            data = [
                {"id": "b", "object": "model", "created": 0, "owned_by": "x"},
                {"id": "a", "object": "model", "created": 0, "owned_by": "x"},
            ]
            return httpx2.Response(200, json={"object": "list", "data": data})
        return httpx2.Response(200, json={**COMPLETION, "choices": []})

    c = _client(handler)
    assert c.list_models() == ["a", "b"]
    with pytest.raises(ProviderError, match="no choices"):
        c.complete([Message(role="user", content="hi")], [])


def test_parse_arguments() -> None:
    assert parse_arguments("") == {}
    assert parse_arguments('{"a": 1}') == {"a": 1}
    with pytest.raises(ValueError, match="JSON object"):
        parse_arguments("[1]")


def test_model_route_parse() -> None:
    r = ModelRoute.parse("nim:nvidia/some-model:v2")
    assert (r.provider, r.model, str(r)) == (
        "nim",
        "nvidia/some-model:v2",
        "nim:nvidia/some-model:v2",
    )
    for bad in ("nim", ":m", "nim:"):
        with pytest.raises(ConfigError):
            ModelRoute.parse(bad)
    with pytest.raises(ConfigError, match="Unknown provider"):
        ModelRoute.parse("acme:m")


def test_resolve_key() -> None:
    assert resolve_key(get_provider("nim"), {"NVIDIA_API_KEY": "x"}) == "x"
    assert resolve_key(get_provider("groq"), {}) is None
    assert resolve_key(get_provider("ollama"), {}) == "ollama"


class _Broken:
    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
        raise ProviderError("down")


def test_router_falls_back_and_reports() -> None:
    hops: list[tuple[str, str]] = []
    router = Router(
        [("a", _Broken()), ("b", FakeLLM(["hello"]))],  # type: ignore[list-item]
        on_fallback=lambda s, d: hops.append((s, d)),
    )
    assert router.complete([], []).message.content == "hello"
    assert hops == [("a", "b")]


def test_router_all_fail_and_empty() -> None:
    with pytest.raises(ProviderError, match="every model route failed"):
        Router([("a", _Broken())]).complete([], [])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="at least one"):
        Router([])


def test_fake_llm_reply_kinds() -> None:
    f = FakeLLM(["text", call("x"), [call("y"), call("z")]])
    assert f.complete([], []).message.content == "text"
    assert f.complete([], []).message.tool_calls[0].name == "x"
    assert len(f.complete([], []).message.tool_calls) == 2
    assert f.complete([], []).message.content == "done"
