import json
from pathlib import Path

import httpx2
import pytest

from sentinel.core.errors import ConfigError, ProviderError
from sentinel.llm import (
    FakeLLM,
    Message,
    ModelRoute,
    OpenAICompatClient,
    RouteHealth,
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


class _Flaky:
    """Times out while ``down`` is set."""

    def __init__(self) -> None:
        self.down = True
        self.calls = 0

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
        self.calls += 1
        if self.down:
            raise ProviderError("nim:primary failed: Request timed out.")
        return FakeLLM(["primary is back"]).complete(messages, tools)


def test_router_skips_a_dead_primary_for_a_while_then_tries_it_again() -> None:
    now = [0.0]
    primary = _Flaky()
    backup = FakeLLM(["backup 1", "backup 2", "backup 3"])
    router = Router(
        [("nim:primary", primary), ("nim:backup", backup)],  # type: ignore[list-item]
        health=RouteHealth(clock=lambda: now[0]),
    )
    assert router.complete([], []).message.content == "backup 1"
    assert router.answered == "nim:backup" and primary.calls == 1
    now[0] = 60.0  # still marked down: the backup answers without waiting for it
    assert router.complete([], []).message.content == "backup 2" and primary.calls == 1
    now[0] = 200.0  # time is up: the primary is tried first again
    assert router.complete([], []).message.content == "backup 3" and primary.calls == 2
    primary.down = False
    now[0] = 400.0
    assert router.complete([], []).message.content == "primary is back"
    assert router.answered == "nim:primary" and router.labels == ["nim:primary", "nim:backup"]


def test_backups_come_from_the_backup_role_and_the_other_roles(tmp_path: Path) -> None:
    from sentinel.services.providers import ProviderService

    providers = ProviderService(tmp_path, {"NVIDIA_API_KEY": "k"})
    providers.set_routes("planner", ["nim:big"])
    providers.set_routes("actor", ["groq:fast", "nim:vision"])
    providers.set_routes("backup", ["openrouter:spare", "nim:small"])
    # The primary's provider (NIM) first, so the same key keeps working.
    assert providers.chain("planner") == [
        "nim:big", "nim:small", "nim:vision", "openrouter:spare", "groq:fast",
    ]  # fmt: skip
    timeouts: list[tuple[str, bool]] = []
    providers.router(
        "planner", factory=lambda r, last: timeouts.append((str(r), last)) or FakeLLM([])
    )
    assert timeouts[0] == ("nim:big", False) and timeouts[-1] == ("groq:fast", True)
    router = providers.router("planner")  # only NIM has a key here
    assert router.labels == ["nim:big", "nim:small", "nim:vision"]


def test_router_says_once_which_backup_answered() -> None:
    said: list[tuple[str, str]] = []
    primary = _Flaky()
    router = Router(
        [("nim:primary", primary), ("nim:backup", FakeLLM(["1", "2", "3"]))],  # type: ignore[list-item]
        on_backup=lambda p, used: said.append((p, used)),
    )
    router.complete([], [])
    router.complete([], [])  # same backup again: said once only
    assert said == [("nim:primary", "nim:backup")]


class _Silent:
    """Starts answering only after ``delay`` seconds (a model that hangs)."""

    def __init__(self, delay: float, text: str = "late") -> None:
        self.delay, self.text, self.calls = delay, text, 0

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
        import time

        self.calls += 1
        time.sleep(self.delay)
        return FakeLLM([self.text]).complete(messages, tools)


class _Streams:
    """Starts streaming at once, but takes a while to finish (a big model thinking)."""

    def complete_streaming(
        self,
        messages: list[Message],
        tools: list[ToolSchema],
        on_first: object,
        stop: object = None,
    ) -> object:
        import time

        on_first()  # type: ignore[operator]
        time.sleep(0.3)
        return FakeLLM(["primary, slow but alive"]).complete(messages, tools)


def test_a_silent_primary_is_hedged_and_skipped_until_a_probe_brings_it_back() -> None:
    import time

    health = RouteHealth(probe_every=0.05, probe_fast=0.1)
    primary = _Silent(0.6, "primary")
    router = Router(
        [("nim:primary", primary), ("nim:backup", FakeLLM(["fast", "fast again"]))],  # type: ignore[list-item]
        health=health,
        hedge_after=0.05,
    )
    began = time.monotonic()
    assert router.complete([], []).message.content == "fast"
    assert time.monotonic() - began < 0.5  # no waiting for the silent primary
    assert health.is_down("nim:primary")
    assert router.complete([], []).message.content == "fast again"  # skipped at once
    primary.delay = 0.0
    for _ in range(100):  # the background probe finds it answering again
        if not health.is_down("nim:primary"):
            break
        time.sleep(0.02)
    assert not health.is_down("nim:primary")
    assert router.complete([], []).message.content == "primary"


def test_a_streaming_primary_that_started_answering_is_not_cut_off() -> None:
    backup = FakeLLM(["backup"])
    router = Router(
        [("nim:big", _Streams()), ("nim:backup", backup)],  # type: ignore[list-item]
        hedge_after=0.05,
    )
    assert router.complete([], []).message.content == "primary, slow but alive"
    assert backup.requests == []  # never asked


class _LateStream:
    """Starts streaming after ``start`` seconds and finishes ``finish`` seconds later."""

    def __init__(self, start: float, finish: float, text: str) -> None:
        self.start, self.finish, self.text = start, finish, text

    def complete_streaming(
        self,
        messages: list[Message],
        tools: list[ToolSchema],
        on_first: object,
        stop: object = None,
    ) -> object:
        import time

        time.sleep(self.start)
        on_first()  # type: ignore[operator]
        time.sleep(self.finish)
        return FakeLLM([self.text]).complete(messages, tools)


def test_quality_first_a_better_model_that_is_answering_beats_a_faster_weaker_one() -> None:
    tiers = {"nim:best": 1, "nim:weaker": 3, "nim:equal": 1}
    router = Router(
        [("nim:best", _LateStream(0.15, 0.25, "best")),  # type: ignore[list-item]
         ("nim:weaker", _LateStream(0.0, 0.1, "weaker"))],  # type: ignore[list-item]
        hedge_after=0.05,
        tier=tiers.get,
    )  # fmt: skip
    assert router.complete([], []).message.content == "best"
    # An equally good backup that finishes first is used: no loss in quality.
    router = Router(
        [("nim:best", _LateStream(0.15, 0.25, "best")),  # type: ignore[list-item]
         ("nim:equal", _LateStream(0.0, 0.1, "equal"))],  # type: ignore[list-item]
        hedge_after=0.05,
        tier=tiers.get,
    )  # fmt: skip
    assert router.complete([], []).message.content == "equal"


def test_skill_score_mixes_exam_and_real_runs() -> None:
    from sentinel.llm.stats import ModelSpeed, ModelStats

    s = ModelSpeed()
    assert s.score() is None and s.tier() is None
    s.exam = 90.0
    assert s.score() == 90.0 and s.tier() == 1
    s.good, s.bad = 5, 4  # too few real answers to count yet
    assert s.score() == 90.0
    s.good, s.bad = 5, 5
    assert s.score() == 78.0 and s.tier() == 2  # 0.7 x 90 + 0.3 x 50
    s.exam = None
    assert s.score() == 50.0 and s.tier() == 3
    s.good, s.bad = 1, 9
    assert s.tier() == 4
    stats = ModelStats()
    stats.record_exam("nim:m", 72.345, "now")
    for good in (True, False, True):
        stats.record_quality("nim:m", good)
    m = stats.speed("nim:m")
    assert (m.exam, m.exam_at, m.good, m.bad) == (72.3, "now", 2, 1)


def test_usable_answers() -> None:
    from sentinel.llm.exam import TOOLS, usable
    from sentinel.llm.types import Completion, Message, ToolCall

    def answer(content: str = "", calls: list[ToolCall] | None = None) -> Completion:
        msg = Message(role="assistant", content=content, tool_calls=calls or [])
        return Completion(message=msg, provider="p", model="m")

    good = ToolCall(id="1", name="browser_click", arguments='{"element": "e1"}')
    assert usable(answer(calls=[good]), TOOLS) is True
    assert usable(answer(calls=[good]), []) is None
    assert usable(answer("thinking about it"), TOOLS) is None
    assert usable(answer(""), TOOLS) is False
    unknown = ToolCall(id="1", name="browser_fly", arguments="{}")
    assert usable(answer(calls=[unknown]), TOOLS) is False
    broken = ToolCall(id="1", name="browser_click", arguments="{not json")
    assert usable(answer(calls=[broken]), TOOLS) is False


def test_exam_partial_credit() -> None:
    from sentinel.llm.exam import run_exam
    from sentinel.llm.types import ToolCall

    replies: list[str | ToolCall | list[ToolCall]] = [
        ToolCall(
            id="c", name="browser_open", arguments='{"url": "https://acme.test/app/societies"}'
        ),
        ToolCall(id="c", name="browser_click", arguments='{"element": "e3"}'),
        ToolCall(id="c", name="browser_type", arguments='{"element": "e3", "text": "x"}'),
        ToolCall(id="c", name="browser_open", arguments='{"url": "https://acme.test/r/42"}'),
        ToolCall(id="c", name="finish", arguments='{"summary": "s", "passed": false}'),
        "Open the page and log in.",
        "Here: {not json}",
    ]
    result = run_exam("fake:m", FakeLLM(replies))
    assert result.answers["open a module from the menu"] == 0.5
    assert sum(result.answers.values()) == 0.5 and result.score == 7.1
    half = run_exam("fake:m", FakeLLM([*["x"] * 5, "1. only step", '{"type": "other"}']))
    assert half.answers["write a plan"] == 0.5
    assert half.answers["answer in the chat format"] == 0.3


# -- ADR-023: stop unused requests, count every token ----------------------------------


def _sse(*chunks: dict[str, object]) -> bytes:
    return b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + (
        b"data: [DONE]\n\n"
    )


def _chunk(content: str | None = None, usage: dict[str, int] | None = None) -> dict[str, object]:
    choices = [] if content is None else [{"index": 0, "delta": {"content": content}}]
    out: dict[str, object] = {
        "id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m",
        "choices": choices,
    }  # fmt: skip
    if usage is not None:
        out["usage"] = usage
    return out


def _stream_response(body: bytes) -> httpx2.Response:
    return httpx2.Response(200, content=body, headers={"content-type": "text/event-stream"})


def test_streamed_answers_ask_for_and_report_token_usage() -> None:
    seen: list[dict[str, object]] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(req.content))
        usage = {"prompt_tokens": 30, "completion_tokens": 4, "total_tokens": 34}
        return _stream_response(_sse(_chunk("hel"), _chunk("lo"), _chunk(usage=usage)))

    out = _client(handler).complete_streaming(
        [Message(role="user", content="hi")], [], lambda: None
    )
    assert out.message.content == "hello"
    assert seen[0]["stream_options"] == {"include_usage": True}
    assert (out.usage.input_tokens, out.usage.output_tokens, out.usage.estimated) == (30, 4, False)


def test_a_provider_that_refuses_stream_options_is_asked_again_without_it() -> None:
    seen: list[dict[str, object]] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.content)
        seen.append(body)
        if "stream_options" in body:
            return httpx2.Response(400, json={"error": {"message": "unknown field stream_options"}})
        return _stream_response(_sse(_chunk("x" * 40)))

    client = _client(handler)
    out = client.complete_streaming([Message(role="user", content="hi")], [], lambda: None)
    assert out.usage.estimated and out.usage.output_tokens == 10
    client.complete_streaming([Message(role="user", content="hi")], [], lambda: None)
    assert ["stream_options" in s for s in seen] == [True, False, False]  # not asked again


def test_a_stopped_stream_ends_with_its_estimated_cost() -> None:
    from sentinel.llm.client import AbandonedError, StopSignal

    def handler(req: httpx2.Request) -> httpx2.Response:
        return _stream_response(_sse(_chunk("a" * 8), _chunk("b" * 400)))

    stop = StopSignal()
    with pytest.raises(AbandonedError) as err:
        _client(handler).complete_streaming(
            [Message(role="user", content="x" * 40)], [], stop.set, stop
        )
    usage = err.value.usage
    assert usage.estimated and usage.input_tokens == 10 and usage.output_tokens == 2


class _HangsUntilStopped:
    """Never starts answering; ends only when the router stops it."""

    def __init__(self) -> None:
        self.stopped = False

    def complete_streaming(
        self, messages: list[Message], tools: list[ToolSchema], on_first: object, stop: object
    ) -> object:
        import time

        from sentinel.llm.client import AbandonedError, StopSignal
        from sentinel.llm.types import Usage

        assert isinstance(stop, StopSignal)
        for _ in range(200):
            if stop.is_set():
                self.stopped = True
                raise AbandonedError("nim:slow", Usage(input_tokens=50, estimated=True))
            time.sleep(0.01)
        raise AssertionError("never stopped")


class _Paid:
    """Answers with the given token usage after ``delay`` seconds (cannot be stopped)."""

    def __init__(self, text: str, tokens: int, delay: float = 0.0) -> None:
        self.text, self.tokens, self.delay = text, tokens, delay

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
        import time

        from sentinel.llm.types import Usage

        time.sleep(self.delay)
        out = FakeLLM([self.text]).complete(messages, tools)
        return out.model_copy(update={"usage": Usage(input_tokens=self.tokens, output_tokens=1)})


def _wait_for(check: object) -> None:
    import time

    for _ in range(100):
        if check():  # type: ignore[operator]
            return
        time.sleep(0.01)


def test_the_losing_request_is_stopped_and_its_tokens_counted_as_wasted() -> None:
    slow = _HangsUntilStopped()
    health = RouteHealth()
    router = Router(
        [("nim:slow", slow), ("nim:fast", _Paid("fast", 20))],  # type: ignore[list-item]
        health=health,
        hedge_after=0.05,
    )
    assert router.complete([], []).message.content == "fast"
    _wait_for(lambda: slow.stopped)
    assert slow.stopped
    stats = health.stats
    _wait_for(lambda: stats.speed("nim:slow").wasted_calls == 1)
    lost, won = stats.speed("nim:slow"), stats.speed("nim:fast")
    assert (lost.wasted_calls, lost.wasted_in, lost.tokens_in, lost.estimated) == (1, 50, 50, True)
    assert (won.tokens_in, won.tokens_out, won.wasted_calls) == (20, 1, 0)


def test_an_answer_that_arrives_after_the_race_is_counted_as_wasted() -> None:
    health = RouteHealth()
    router = Router(
        [("nim:late", _Paid("late", 70, delay=0.2)), ("nim:fast", _Paid("fast", 20))],  # type: ignore[list-item]
        health=health,
        hedge_after=0.05,
    )
    assert router.complete([], []).message.content == "fast"
    stats = health.stats
    _wait_for(lambda: stats.speed("nim:late").wasted_calls == 1)
    assert stats.speed("nim:late").wasted_in == 70
    assert stats.speed("nim:fast").wasted_calls == 0


def test_model_rank_shows_token_use() -> None:
    from sentinel.services.providers import ModelRank

    m = ModelRank(route="nim:a", roles=[], tokens_in=11000, tokens_out=1300,
                  wasted_calls=2, wasted_tokens=900, estimated=True)  # fmt: skip
    assert m.usage_line() == "12.3k tokens (900 wasted on 2 unused answers) ~"
    assert ModelRank(route="nim:b", roles=[]).usage_line() == ""


def test_thinking_text_counts_in_the_estimate() -> None:
    thinking = {
        "id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m",
        "choices": [{"index": 0, "delta": {"reasoning_content": "t" * 80}}],
    }  # fmt: skip

    def handler(req: httpx2.Request) -> httpx2.Response:
        body = json.loads(req.content)
        if "stream_options" in body:
            return httpx2.Response(400, json={"error": {"message": "no stream_options"}})
        return _stream_response(_sse(thinking, _chunk("ok")))

    out = _client(handler).complete_streaming([Message(role="user", content="x")], [], lambda: None)
    assert out.message.content == "ok"  # thinking is not part of the answer
    assert out.usage.estimated and out.usage.output_tokens == 21  # (80 + 2) chars / 4
