"""ADR-040: answers appear as they are written; a fast model for talking."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from sentinel.llm import FakeLLM, LLMClient, Message, ToolSchema
from sentinel.llm.client import Completion
from sentinel.llm.router import Router
from sentinel.ports import ProgressSink, RecordingProgressSink
from sentinel.services.chat import AnswerStream
from sentinel.services.providers import ProviderService
from sentinel.workspace.keys import MemoryKeyStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build, _Yes

REPLY = '{"type": "answer", "text": "The cart \\"works\\".\\nMostly \\u2713", "options": []}'


def _pieces(text: str, size: int = 4) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)]


def test_only_the_answer_text_is_shown_while_it_is_written() -> None:
    shown: list[str] = []
    live = AnswerStream(shown.append)
    for piece in _pieces(REPLY):
        live.feed(piece)
    live.finish()
    assert "".join(shown) == live.text == 'The cart "works".\nMostly \u2713'
    quiet: list[str] = []
    task = AnswerStream(quiet.append)
    for piece in _pieces('{"type": "task", "instruction": "Open the cart", "why": "w"}'):
        task.feed(piece)
    fenced = AnswerStream(quiet.append)
    fenced.feed('```json\n{"type": "answer", "text": "Hi')
    fenced.finish()
    assert quiet == ["Hi"] and fenced.text == "Hi"


class _Streaming:
    """A model that writes its answer piece by piece, like a streamed provider."""

    def __init__(self, text: str) -> None:
        self._fake = FakeLLM([text])

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
        return self._fake.complete(messages, tools)

    def complete_streaming(
        self,
        messages: list[Message],
        tools: list[ToolSchema],
        on_first: Callable[[], None],
        stop: object = None,
        on_text: Callable[[str], None] | None = None,
    ) -> Completion:
        result = self._fake.complete(messages, tools)
        on_first()
        for piece in _pieces(result.message.content):
            if on_text is not None:
                on_text(piece)
        return result


def test_router_passes_on_the_text_of_the_route_that_writes() -> None:
    got: list[str] = []
    router = Router([("fast", _Streaming("hello there"))])
    out = router.complete([Message(role="user", content="hi")], [], on_text=got.append)
    assert "".join(got) == "hello there" == out.message.content and router.spoke == "fast"
    plain = Router([("plain", FakeLLM(["all at once"]))])
    got.clear()
    plain.complete([Message(role="user", content="hi")], [], on_text=got.append)
    assert got == ["all at once"]  # a model that cannot stream still shows its answer


def test_the_chat_answer_is_shown_as_it_is_written(tmp_path: Path) -> None:
    _shop(tmp_path)
    router = Router([("fast", _Streaming(REPLY))])

    def talk(_sink: ProgressSink) -> LLMClient:
        return router

    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    chat._llm = talk  # type: ignore[attr-defined]
    session = chat.start("shop")
    sink = RecordingProgressSink()
    reply = chat.turn(session, "does the cart work?", approvals=_Yes(), sink=sink)
    deltas = [e.message for e in sink.events if e.kind == "chat.delta"]
    assert len(deltas) > 3 and "".join(deltas) == reply.streamed
    assert reply.kind == "answer" and reply.streamed.startswith('The cart "works"')
    again = chat.turn(session, "/status", approvals=_Yes(), sink=sink)
    assert again.streamed == ""  # nothing written live for a command


def test_the_chat_role_uses_its_own_fast_model_else_the_planners(tmp_path: Path) -> None:
    providers = ProviderService(tmp_path, {"NVIDIA_API_KEY": "k"})
    providers.set_routes("planner", ["nim:big"])
    providers.set_routes("actor", ["nim:actor"])
    assert providers.router("chat").labels[0] == "nim:big"
    providers.set_routes("chat", ["nim:fast"])
    assert providers.router("chat").labels[0] == "nim:fast"
    assert "nim:fast" in providers.router("actor").labels  # also a backup, like any model


def test_the_chat_talks_more_freely_than_the_agent_works(tmp_path: Path) -> None:
    from sentinel.llm.client import OpenAICompatClient

    providers = ProviderService(tmp_path, {"NVIDIA_API_KEY": "k"})
    providers.set_routes("planner", ["nim:big"])

    def heat(role: str) -> float:
        client = providers.router(role)._chain[0][1]  # type: ignore[attr-defined]
        assert isinstance(client, OpenAICompatClient)
        return client.temperature

    assert heat("chat") > heat("planner") == 0.2


def test_the_terminal_does_not_print_an_answer_twice() -> None:
    from sentinel.interfaces.cli.app import _already_shown  # type: ignore[attr-defined]
    from sentinel.services.chat import ChatReply

    same = ChatReply(kind="answer", text="The cart  works.", streamed="The cart works.")
    other = ChatReply(kind="answer", text="Login is broken today.", streamed="The cart works.")
    assert _already_shown(same) and not _already_shown(other)
    assert not _already_shown(ChatReply(kind="answer", text="x"))
