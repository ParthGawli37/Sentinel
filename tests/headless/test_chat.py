"""Headless counterpart of `sentinel chat` (ADR-012)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest

from sentinel.adapters.api.http import HttpAdapter
from sentinel.core.errors import ProviderError
from sentinel.llm import FakeLLM, LLMClient, Message, ToolSchema
from sentinel.llm.fake import call
from sentinel.ports import (
    ApprovalDecision,
    ApprovalRequest,
    HeadlessApprovalPort,
    ProgressSink,
    RecordingProgressSink,
)
from sentinel.services import (
    ChatService,
    FindingsService,
    ProjectService,
    QAService,
    ReportService,
    TaskService,
)
from sentinel.services.chat import parse_intent
from sentinel.tools import ScreenTracker, Toolkit, common_tools, finish_tool, http_get_tool
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import Project

SITE = "https://shop.test"


class _Yes:
    def __init__(self) -> None:
        self.asked: list[ApprovalRequest] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append(request)
        return ApprovalDecision.ALLOW


def _handler(request: httpx2.Request) -> httpx2.Response:
    if request.url.path == "/cart":
        return httpx2.Response(500, text="Internal error: cart service down")
    return httpx2.Response(200, html="<h1>Shop</h1>")


def _chat(home: Path, llm: LLMClient) -> ChatService:
    http = HttpAdapter(httpx2.Client(transport=httpx2.MockTransport(_handler)))

    def factory(_sink: ProgressSink) -> LLMClient:
        return llm

    def tools(p: Project) -> Toolkit:
        from sentinel.reporting.findings import FindingStore

        return Toolkit(
            [
                *common_tools(ScreenTracker(), KnowledgeStore(p.db), FindingStore(p.db)),
                http_get_tool(http),
                finish_tool(),
            ]
        )

    reports = ReportService(home)
    tasks = TaskService(
        home,
        llm=factory,
        tools=tools,
        reporter=lambda project, task: Path(reports.build(project, task).html),
    )
    return ChatService(
        home,
        llm=factory,
        tasks=tasks,
        qa=QAService(home, tasks),
        findings=FindingsService(home),
        reports=reports,
        routes=lambda: {"planner": [], "actor": ["nim:m"]},
    )


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    ProjectService(tmp_path).create("shop", url=SITE)
    return tmp_path


def _j(**obj: object) -> str:
    return json.dumps(obj)


def test_chat_answers_from_records_then_runs_a_confirmed_task(shop: Path) -> None:
    llm = FakeLLM(
        [
            _j(type="answer", text="No runs yet. Want me to check the cart?"),
            "Sure: " + _j(type="task", instruction=f"Open {SITE}/cart", why="you asked"),
            "plan",
            call("http_get", url=SITE + "/cart"),
            call(
                "record_finding",
                title="Cart is broken",
                severity="high",
                description="500",
                expected="200",
                actual="Internal error: cart service down",
                evidence_ids=[],
            ),
            call("finish", summary="Cart returns 500.", passed=False),
            _j(type="answer", text="The cart failed with HTTP 500."),
            _j(type="recheck", finding="", why="x"),
        ]
    )
    chat = _chat(shop, llm)
    session = chat.start("shop")
    sink = RecordingProgressSink()
    yes = _Yes()

    first = chat.turn(session, "what failed?", approvals=yes, sink=sink)
    assert first.kind == "answer" and "No runs yet" in first.text
    assert "Recent runs (newest first):\n(none)" in llm.requests[0][0].content

    second = chat.turn(session, "check the cart", approvals=yes, sink=sink)
    assert second.kind == "task" and second.ran and "failed" in second.text
    assert second.report and Path(second.report).exists()
    assert yes.asked[0].target == f"Open {SITE}/cart"

    third = chat.turn(session, "and now?", approvals=yes, sink=sink)
    assert third.text == "The cart failed with HTTP 500."
    context = llm.requests[-1][0].content
    assert "Cart is broken" in context and "http_get FAILED" in context
    # The conversation so far is sent back to the model.
    assert [m.role for m in llm.requests[-1][1:]] == ["user", "assistant"] * 2 + ["user"]

    empty = chat.turn(session, "recheck it", approvals=yes, sink=sink)
    assert "could not tell" in empty.text

    resumed = chat.start("shop", resume=True)
    assert resumed.id == session.id and len(resumed.history) == 8
    assert chat.start("shop").id != session.id


def test_declined_and_unreachable_model(shop: Path) -> None:
    llm = FakeLLM([_j(type="qa", area="login", why="QA pass")])
    chat = _chat(shop, llm)
    session = chat.start("shop")
    no = chat.turn(
        session, "test login", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert no.kind == "qa" and not no.ran and "not running" in no.text

    class _Down:
        def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
            raise ProviderError("no key")

    down = _chat(shop, _Down())  # type: ignore[arg-type]
    reply = down.turn(session, "hi", approvals=_Yes(), sink=RecordingProgressSink())
    assert reply.kind == "error" and "not reachable" in reply.text
    blank = down.turn(session, "  ", approvals=_Yes(), sink=RecordingProgressSink())
    assert "/help" in blank.text


def test_slash_commands(shop: Path) -> None:
    llm = FakeLLM(
        [
            "plan",
            call("http_get", url=SITE + "/cart"),
            call(
                "record_finding",
                title="Cart is broken",
                severity="high",
                description="500",
                expected="200",
                actual="Internal error: cart service down",
                evidence_ids=[],
            ),
            call("finish", summary="Cart returns 500.", passed=False),
            # /qa: design one case; HeadlessApprovalPort then declines running it.
            "plan",
            call(
                "save_test_case",
                title="Cart opens",
                priority="high",
                steps=[f"Open {SITE}/cart"],
                expected="Cart page",
            ),
            call("finish", summary="1 case", passed=True),
        ]
    )
    chat = _chat(shop, llm)
    session = chat.start("shop")

    def say(text: str) -> str:
        return chat.turn(
            session, text, approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
        ).text

    assert "/recheck ID" in say("/help")
    assert say("/status") == "No runs yet."
    assert say("/findings") == "No findings yet."
    assert "No test cases" in say("/cases")
    assert "No runs yet" in say("/report")
    assert "Usage: /run" in say("/run")
    assert "failed" in say(f"/run Open {SITE}/cart")
    assert "[done]" in say("/status")
    fid = say("/findings").split()[1]
    assert "verified" in say(f"/recheck {fid}")
    assert "rejected" in say(f"/reject {fid}")
    assert "verified" in say(f"/verify {fid}")
    assert say("/report").startswith("Report: ")
    assert say("/summary").startswith("Summary: ")
    assert "actor: nim:m" in say("/models")
    assert "Not run yet" in say("/qa cart")
    assert "TC-01" in say("/cases")
    assert "Approved: TC-01" in say("/approve all")
    assert "Unknown command" in say("/dance")
    assert (
        chat.turn(
            session, "/exit", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
        ).kind
        == "exit"
    )


def test_parse_intent() -> None:
    assert parse_intent("just words").text == "just words"
    assert parse_intent('{"type": "boom"}').type == "answer"
    assert parse_intent('```json\n{"type": "qa", "area": "login"}\n```').area == "login"
    assert parse_intent("").text == ""
