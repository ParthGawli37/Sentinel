"""Sentinel checks on its own whether an app works (ADR-032), headless."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2

from sentinel.adapters.api.http import HttpAdapter
from sentinel.history.store import StepRecord
from sentinel.llm import FakeLLM, LLMClient, ToolCall
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import ApprovalDecision, ApprovalRequest, ProgressSink, RecordingProgressSink
from sentinel.reporting.findings import Finding, FindingStore, Severity, Verification
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services import ChatService, FindingsService, QAService, ReportService, TaskService
from sentinel.services.investigate import (
    InvestigateService,
    LookOnlyApprovals,
    Verdict,
    judge,
)
from sentinel.tools import ScreenTracker, Toolkit, common_tools, finish_tool, http_get_tool
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import Project, ProjectStore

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
    if request.url.path == "/down":
        return httpx2.Response(503, text="Service unavailable")
    return httpx2.Response(200, html="<h1>Shop</h1>")


def _build(home: Path, llm: LLMClient) -> tuple[ChatService, InvestigateService]:
    http = HttpAdapter(httpx2.Client(transport=httpx2.MockTransport(_handler)))

    def factory(_sink: ProgressSink) -> LLMClient:
        return llm

    def tools(p: Project) -> Toolkit:
        return Toolkit(
            [
                *common_tools(ScreenTracker(), KnowledgeStore(p.db), FindingStore(p.db)),
                http_get_tool(http),
                finish_tool(),
            ]
        )

    reports = ReportService(home)
    tasks = TaskService(home, llm=factory, tools=tools)
    qa = QAService(home, tasks)
    investigate = InvestigateService(
        home, tasks, qa, reporter=lambda project, task: Path(reports.build(project, task).html)
    )
    chat = ChatService(
        home,
        llm=factory,
        tasks=tasks,
        qa=qa,
        findings=FindingsService(home),
        reports=reports,
        routes=lambda: {"planner": [], "actor": ["nim:m"]},
        investigate=investigate,
    )
    return chat, investigate


def _finding(title: str) -> list[ToolCall]:
    return [
        call(
            "record_finding",
            title=title,
            severity="high",
            description="The cart page fails.",
            expected="The cart opens",
            actual="Internal error: cart service down",
            url=SITE + "/cart",
            evidence_ids=[],
        )
    ]


def test_a_picked_check_runs_on_its_own_then_asks_the_kind_before_more(
    tmp_path: Path,
) -> None:
    llm = FakeLLM(
        [
            "1. open the home page 2. visit every page",
            call("http_get", url=SITE + "/"),
            call("http_get", url=SITE + "/cart"),
            *_finding("Cart page shows a server error"),
            call("finish", summary="Checked 2 pages; the cart is broken.", passed=False),
        ]
    )
    chat, _ = _build(tmp_path, llm)
    session = chat.start()
    sink = RecordingProgressSink()
    yes = _Yes()

    opened = chat.turn(session, f"{SITE}/", approvals=yes, sink=sink)
    assert opened.text.startswith(f"New site: {SITE}/ (project shop).") and not opened.ran
    got = chat.turn(session, opened.options[0].command, approvals=yes, sink=sink)
    assert got.kind == "investigate" and session.project == "shop"
    assert "It works, with problems. I checked 2 pages: 1 problem found." in got.text
    assert "Cart page shows a server error (high, confirmed by a re-check)" in got.text
    assert "I only looked." in got.text and got.report
    assert [o.command for o in got.options] == [
        "/findings",
        "/qa main user flows",
        "/investigate",
    ]
    assert got.options[0].recommended
    assert not yes.asked  # the pick was the yes
    assert any(e.kind == "investigate.step" for e in sink.events)
    target = ProjectStore(tmp_path).get("shop").targets[0]
    assert target.env is EnvClass.STAGING and not target.kind_confirmed
    p = ProjectStore(tmp_path).open("shop")
    try:
        assert [f.status for f in FindingStore(p.db).list()] == [Verification.VERIFIED]
    finally:
        p.close()

    # More than looking: the kind of site is asked first, then what was asked is offered.
    ask = chat.turn(session, "/qa cart", approvals=yes, sink=sink)
    assert ask.kind == "site" and ask.text.startswith("Before I do more than look")
    assert session.pending_site == f"{SITE}/" and session.pending_request == "/qa cart"
    done = chat.turn(session, ask.options[1].command, approvals=yes, sink=sink)
    assert done.text.startswith("Saved: a live site.")
    assert done.options[0].command == "/qa cart" and done.options[0].recommended
    target = ProjectStore(tmp_path).get("shop").targets[0]
    assert target.env is EnvClass.PRODUCTION and target.kind_confirmed
    assert session.pending_site == "" and session.pending_request == ""
    assert not yes.asked


def test_check_again_in_words_works_broken_and_not_checked(tmp_path: Path) -> None:
    llm = FakeLLM(
        [
            # picked: everything opens cleanly
            "plan",
            call("http_get", url=SITE + "/"),
            call("finish", summary="All fine.", passed=True),
            # "is it working now?" -> the model says investigate
            json.dumps({"type": "investigate", "why": "check again"}),
            "plan",
            call("finish", summary="Could not start.", passed=False),
        ]
    )
    chat, investigate = _build(tmp_path, llm)
    session = chat.start()
    sink = RecordingProgressSink()
    chat.turn(session, SITE, approvals=_Yes(), sink=sink)
    ok = chat.turn(session, "/investigate", approvals=_Yes(), sink=sink)
    assert "It works. I checked 1 page: every page checked opened cleanly." in ok.text
    assert ok.options[0].command == "/qa main user flows" and ok.options[0].recommended
    again = chat.turn(session, "is it working now?", approvals=_Yes(), sink=sink)
    assert again.text.startswith("I could not check it.")
    assert again.options[-1].command == "/investigate" and again.options[-1].recommended

    # The same site again: checked again, and the person's Esc stops it.
    stop = CancellationToken()
    stop.cancel()
    stopped = investigate.run("shop", sink=sink, cancel=stop)
    assert stopped.limit == "stopped by you"
    timed = investigate.run("shop", sink=sink, minutes=0)
    assert timed.limit == "stopped at the 0-minute limit"


def test_judge_from_records_only() -> None:
    def step(tool: str, ok: bool = True, obs: str = "", decision: str = "allow") -> StepRecord:
        return StepRecord(
            task_id="t", seq=1, tool=tool, arguments="{}", decision=decision, ok=ok,
            observation=obs, evidence_ids=[], created_at="",
        )  # fmt: skip

    def finding(sev: Severity, status: Verification = Verification.UNVERIFIED) -> Finding:
        return Finding(
            id="fd_1", task_id="t", title="Bad", severity=sev, description="", expected="",
            actual="", url="", evidence_ids=[], status=status, status_note="", created_at="",
        )  # fmt: skip

    assert judge([], [], app=False)[0] is Verdict.NOT_CHECKED
    assert judge([step("browser_open", decision="deny")], [], app=False)[0] is Verdict.NOT_CHECKED
    down = judge(
        [step("browser_open", ok=False, obs="Now on page: 'x' at y\nHTTP status: 503")],
        [],
        app=False,
    )
    assert down[:2] == (Verdict.BROKEN, "it does not open")
    crash = judge([step("android_launch"), step("android_tap", obs="APP CRASHED")], [], app=True)
    assert crash[0] is Verdict.BROKEN and crash[2] == 2
    page = "Now on page: 'Home' at https://a.test/\n"
    assert judge([step("browser_open", obs=page)], [finding(Severity.CRITICAL)], app=False)[:2] == (
        Verdict.BROKEN,
        "critical problem: Bad",
    )
    noisy = page + "Console errors: TypeError: x is undefined"
    assert judge([step("browser_open", ok=False, obs=noisy)], [], app=False)[:2] == (
        Verdict.PROBLEMS,
        "the pages showed 1 error",
    )
    rejected = finding(Severity.HIGH, Verification.REJECTED)
    assert judge([step("browser_open", obs=page)], [rejected], app=False) == (
        Verdict.WORKS,
        "every page checked opened cleanly",
        1,
    )


def test_look_only_answers() -> None:
    look = LookOnlyApprovals()

    def ask(action: str, plain: str, permission: str = "execute") -> ApprovalDecision:
        return look.request(
            ApprovalRequest(action=action, target="x", permission=permission, plain=plain)
        )

    allow, deny = ApprovalDecision.ALLOW, ApprovalDecision.DENY
    assert ask("browser_click", 'Click tab "Orders"') is allow
    assert ask("browser_click", 'Click link "New employee"') is allow  # opens a form
    assert ask("browser_click", 'Click button "Save changes"') is deny
    assert ask("browser_click", 'Click button "Log out"') is deny
    assert ask("browser_click", "Click an element") is deny  # nobody can say what it does
    assert ask("browser_click", 'Click element "e7"') is deny
    assert ask("android_tap", 'Tap "Submit"') is deny
    assert ask("android_tap", 'Tap "Settings"') is allow
    assert ask("android_tap", "Tap an unnamed control") is deny
    assert ask("android_tap", "Tap a7") is deny
    assert ask("browser_type", 'Type "a" into field "Name"') is deny
    assert ask("browser_press", "Press Escape") is allow
    assert ask("browser_press", "Press Enter") is deny
    assert ask("browser_login", "Log in with the saved test account") is allow
    assert ask("browser_click", 'Click button "Delete"', permission="delete") is deny
