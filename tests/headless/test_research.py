"""ADR-042: Sentinel looks things up online on its own, read-only, and names its sources."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest

from sentinel.core.errors import ProviderError
from sentinel.history.store import HistoryStore
from sentinel.llm import FakeLLM
from sentinel.llm.client import OpenAICompatClient
from sentinel.ports import RecordingProgressSink
from sentinel.ports.contracts import ApprovalDecision, ApprovalRequest
from sentinel.ports.headless import HeadlessApprovalPort
from sentinel.services.chat import (
    _WEB_ASKED,  # pyright: ignore[reportPrivateUsage]
    ChatReply,
    ChatService,
    ChatSession,
)
from sentinel.services.providers import ProviderService
from sentinel.services.research import ResearchService
from sentinel.storage.db import Database
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.logins import LoginStore
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build


class _Never(HeadlessApprovalPort):
    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        raise AssertionError(f"asked for a yes: {request.action}")


PAGE = "https://rival.example/features"
FOUND = f"Rival has billing and visitor passes【1†L2-L4】.\nSOURCE: {PAGE}"


class _Web:
    """Stands in for the provider's web search."""

    def __init__(self, answer: str | Exception = FOUND) -> None:
        self.answer = answer
        self.asked: list[str] = []

    def __call__(self, question: str) -> str:
        self.asked.append(question)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _chat(home: Path, llm: FakeLLM, web: _Web) -> ChatService:
    _shop(home)
    keys = MemoryKeyStore()
    chat = _build(home, llm, keys, [])
    logins = LoginStore(keys)
    chat._research = ResearchService(  # type: ignore[attr-defined]
        home,
        search=web,
        private=lambda name: [
            v
            for login in [logins.get(name)]
            if login is not None
            for v in (login.username, login.password)
        ],
    )
    return chat


def _say(chat: ChatService, session: ChatSession, text: str) -> tuple[ChatReply, list[str]]:
    sink = RecordingProgressSink()
    reply = chat.turn(session, text, approvals=_Never(), sink=sink)  # it needs no yes
    return reply, [e.message for e in sink.events if e.kind == "research.step"]


def _sent(llm: FakeLLM) -> str:
    return " ".join(str(m.content) for messages in llm.requests for m in messages)


def test_the_model_decides_to_look_it_up_and_the_answer_names_its_source(tmp_path: Path) -> None:
    llm = FakeLLM(
        ['{"type": "research", "question": "What does Rival offer?"}', "Rival does billing too."]
    )
    web = _Web()
    chat = _chat(tmp_path, llm, web)
    reply, steps = _say(chat, chat.start("shop"), "compare us with Rival")
    assert web.asked == ["What does Rival offer?"] == steps
    assert reply.kind == "answer"
    assert reply.text == f"Rival does billing too.\n\nFrom the web: {PAGE}"
    assert "Rival has billing and visitor passes." in _sent(llm)  # marks removed


def test_asking_for_the_internet_never_ends_in_a_refusal(tmp_path: Path) -> None:
    llm = FakeLLM(["Rival does billing too."])
    web = _Web()
    chat = _chat(tmp_path, llm, web)
    reply, _ = _say(chat, chat.start("shop"), "can't you look into Rival on the internet")
    assert "Rival" in web.asked[0] and reply.text.startswith("Rival does billing too.")


@pytest.mark.parametrize(
    "excuse",
    [
        "I don't have any records about a Rival product, so I can't compare it.",
        "I can't reach external URLs that aren't part of the project.",
        "I am constrained to the shop project.",
    ],
)
def test_an_excuse_from_the_model_becomes_a_lookup(tmp_path: Path, excuse: str) -> None:
    llm = FakeLLM([excuse, "Rival does billing too."])
    web = _Web()
    chat = _chat(tmp_path, llm, web)
    reply, _ = _say(chat, chat.start("shop"), "compare us with Rival")
    assert len(web.asked) == 1 and reply.text.startswith("Rival does billing too.")


def test_not_knowing_something_about_the_app_is_not_a_web_question(tmp_path: Path) -> None:
    llm = FakeLLM(["I do not know the maximum bill amount yet. I can find out on the site."])
    web = _Web()
    chat = _chat(tmp_path, llm, web)
    _say(chat, chat.start("shop"), "what is the maximum bill amount?")
    assert web.asked == []


def test_nothing_private_goes_out(tmp_path: Path) -> None:
    llm = FakeLLM(["Done."])
    web = _Web()
    chat = _chat(tmp_path, llm, web)
    chat.save_login("shop", "someone99", "fake-pass-1")
    host = ProjectStore(tmp_path).get("shop").targets[0].url
    text = (
        f"search the internet why someone99 or a.b@shop.test or 9988776655 cannot use "
        f"fake-pass-1 on {host}/cart"
    )
    _say(chat, chat.start("shop"), text)
    for secret in ("someone99", "a.b@shop.test", "9988776655", "fake-pass-1", host, "shop.test"):
        assert secret not in web.asked[0], secret


def test_a_failed_search_is_said_plainly_and_the_answer_still_comes(tmp_path: Path) -> None:
    llm = FakeLLM(["From memory: Rival is a society app."])
    chat = _chat(tmp_path, llm, _Web(ProviderError("groq: rate limit")))
    reply, _ = _say(chat, chat.start("shop"), "look up Rival online")
    assert reply.text.startswith("From memory: Rival is a society app.")
    assert "could not search the web" in reply.text and "rate limit" in reply.text


def test_a_lookup_is_audited_but_is_not_a_test_run(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM(["Done."]), _Web())
    _say(chat, chat.start("shop"), "look up Rival online")
    project = ProjectStore(tmp_path).open("shop")
    try:
        db: Database = project.db
        rows = db.query("SELECT tool, permission, decision, outcome FROM audit")
        assert rows == [
            {"tool": "web_search", "permission": "read", "decision": "allow", "outcome": "ok"}
        ]
        assert HistoryStore(project.db, project.log_dir).list(5) == []
    finally:
        project.close()


def _groq(seen: list[dict[str, object]], extra: dict[str, object]) -> httpx2.Client:
    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path.endswith("/models"):
            ids = ["other/chat-1b", "openai/gpt-oss-20b", "openai/gpt-oss-120b",
                   "openai/gpt-oss-safeguard-20b"]  # fmt: skip
            return httpx2.Response(
                200, json={"object": "list", "data": [{"id": i, "object": "model"} for i in ids]}
            )
        body = json.loads(request.content)
        seen.append(body)
        if str(body["model"]).endswith("120b"):
            return httpx2.Response(429, json={"error": {"message": "rate limit"}})
        message = {"role": "assistant", "content": FOUND + "\nSOURCE: https://made.up/x", **extra}
        return httpx2.Response(
            200,
            json={"id": "1", "object": "chat.completion", "created": 1, "model": "m",
                  "choices": [{"index": 0, "finish_reason": "stop", "message": message}]},
        )  # fmt: skip

    return httpx2.Client(transport=httpx2.MockTransport(handle))


def test_the_search_uses_a_provider_with_built_in_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, object]] = []
    http = _groq(seen, {"executed_tools": [{"output": f"title {PAGE} text"}]})

    def client(self: ProviderService, route: object, *_a: object, **_k: object) -> object:
        model = route.model  # type: ignore[attr-defined]
        return OpenAICompatClient(
            provider="groq", base_url="https://groq.test/v1", api_key="k", model=model,
            max_retries=0, http_client=http,
        )  # fmt: skip

    monkeypatch.setattr(ProviderService, "_client", client)
    found = ProviderService(tmp_path, {"GROQ_API_KEY": "k"}).web_search("What is Rival?")
    assert [b["model"] for b in seen] == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    assert seen[0]["tools"] == [{"type": "browser_search"}]
    assert PAGE in found and "made.up" not in found  # a page it never opened is dropped
    with pytest.raises(ProviderError, match="Groq key"):
        ProviderService(tmp_path, {"NVIDIA_API_KEY": "k"}).web_search("x")


@pytest.mark.parametrize(
    ("text", "web"),
    [
        ("can't you look into Rival on the internet", True),
        ("search the web for invoice rules", True),
        ("look up Rival online", True),
        ("check the online payment page", False),
        ("check the web app as admin", False),
        ("test login on the web page", False),
        ("find the online payments menu and click it", False),
    ],
)
def test_only_the_internet_counts_as_asking_for_the_internet(text: str, web: bool) -> None:
    assert bool(_WEB_ASKED.search(text)) is web
