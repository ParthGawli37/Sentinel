"""ADR-034: paste what to test, then do it for me, show me or guide me."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from sentinel.adapters.browser.playwright_adapter import Element, PageState
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import ApprovalRequest, RecordingProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.qa import GuidedApprovals
from sentinel.tools import browser
from sentinel.tools.contract import ToolContext, ToolOutput
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectProfile, ProjectStore, Target
from tests.headless.test_roles_and_guide import SITE, _build, _Yes

MESSAGE = (
    "Hi team, pls check bill generation for flat A-101 as society manager and that the "
    "bill shows in the list. Thanks"
)


def _steps(**extra: Any) -> str:
    body = {
        "type": "steps",
        "title": "Bill generation for A-101",
        "role": "society manager",
        "area": "Bills",
        "steps": ["Open Bills in the left menu", "Click Generate bill", "Pick flat A-101"],
        "expected": "The new bill for A-101 shows in the list",
        **extra,
    }
    return json.dumps(body)


def _shop(home: Path) -> None:
    ProjectStore(home).create(
        ProjectProfile(
            name="shop", targets=[Target(name="d", url=SITE + "/", env=EnvClass.STAGING)]
        )
    )


def test_pasted_message_becomes_a_test_then_do_it_for_me(tmp_path: Path) -> None:
    _shop(tmp_path)
    seen: list[str] = []
    llm = FakeLLM(
        [
            _steps(),
            _steps(
                case="TC-01",
                steps=["Open Bills", "Click Generate bill", "Pick A-101", "Download the bill"],
            ),
            "plan",
            call("browser_open", url=SITE + "/"),
            call("case_result", status="passed", actual="The bill is in the list", evidence_ids=[]),
            call("finish", summary="Bill made.", passed=True),
            '{"type": "answer", "text": "Done.", "options": []}',
        ]  # type: ignore[list-item]
    )
    chat = _build(tmp_path, llm, MemoryKeyStore(), seen)
    chat.save_login("shop", "sm@shop.test", "pw-sm-1", "Society Manager")
    session = chat.start("shop")
    ProjectStore(tmp_path).update(
        ProjectStore(tmp_path)
        .get("shop")
        .model_copy(
            update={
                "targets": [
                    Target(name="d", url=SITE + "/", env=EnvClass.STAGING, kind_confirmed=True)
                ]
            }
        )
    )
    sink = RecordingProgressSink()
    test = chat.turn(session, MESSAGE, approvals=_Yes(), sink=sink)
    assert test.text.startswith("Test TC-01: Bill generation for A-101 as Society Manager")
    assert "1. Open Bills in the left menu" in test.text
    assert [o.command for o in test.options] == [
        "/do TC-01",
        "/show TC-01",
        "/guideme TC-01",
        "/steps TC-01",
    ]
    changed = chat.turn(session, "also download the bill at the end", approvals=_Yes(), sink=sink)
    assert "4. Download the bill" in changed.text and changed.text.startswith("Test TC-01")
    assert "TC-01: Bill generation for A-101 as Society Manager" in str(llm.requests[1][0].content)

    yes = _Yes()
    done = chat.turn(session, "/do TC-01", approvals=yes, sink=sink)
    assert "1 passed" in done.text or "passed" in done.text, done.text
    assert seen == ["Society Manager"]  # signed in as the role
    case = chat._qa.case("shop", "TC-01")  # type: ignore[attr-defined]
    assert case.status.value == "approved" and case.role == "Society Manager"


def test_role_not_saved_offers_the_login_first_and_steps_shows_the_test(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM([_steps(role="gate keeper"), '{"type": "answer", "text": "x"}'])  # type: ignore[list-item]
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("shop")
    reply = chat.turn(session, MESSAGE, approvals=_Yes(), sink=RecordingProgressSink())
    assert reply.options[0].command == "/login Gate Keeper" and reply.options[0].recommended
    assert "no saved login for 'gate keeper'" in reply.text
    assert sum(o.recommended for o in reply.options) == 1
    shown = chat.turn(session, "/steps TC-01", approvals=_Yes(), sink=RecordingProgressSink())
    assert "Tell me what to change" in shown.text and "Expected:" in shown.text
    empty = chat._steps(session, chat_intent(), "")  # type: ignore[attr-defined]
    assert "What should I test" in empty.text


def chat_intent():  # type: ignore[no-untyped-def]
    from sentinel.services.chat import Intent

    return Intent(type="steps")


def test_guide_me_runs_paced_and_only_looks(tmp_path: Path) -> None:
    _shop(tmp_path)
    paced: list[bool] = []
    llm = FakeLLM(
        [
            _steps(role=""),
            "plan",
            call("browser_open", url=SITE + "/"),
            call(
                "case_result", status="passed", actual="The person made the bill", evidence_ids=[]
            ),
            call("finish", summary="Guided.", passed=True),
            '{"type": "answer", "text": "Done.", "options": []}',
        ]  # type: ignore[list-item]
    )
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    tools = chat._tasks._tools  # type: ignore[attr-defined]

    def watch(p: Any) -> Any:
        paced.append(p.paced)
        return tools(p)

    chat._tasks._tools = watch  # type: ignore[attr-defined]
    session = chat.start("shop")
    chat.turn(session, MESSAGE, approvals=_Yes(), sink=RecordingProgressSink())
    done = chat.turn(session, "/guideme TC-01", approvals=_Yes(), sink=RecordingProgressSink())
    assert paced == [True] and "passed" in done.text
    assert "Guide me: the person does these steps" in chat._tasks.list("shop")[0].instruction  # type: ignore[attr-defined]
    assert not chat.show_browser()  # put back as it was

    look = GuidedApprovals()
    for action, ok in (("browser_login", True), ("browser_click", False), ("browser_type", False)):
        req = ApprovalRequest(action=action, target="x", permission="execute", reason="r")
        assert (look.request(req).value == "allow") is ok


class _Session:
    """A page that changes after the second look (the person clicked)."""

    def __init__(self, changes: bool) -> None:
        self.looks = 0
        self.changes = changes
        self.current_url = SITE + "/"

    def read(self) -> PageState:
        self.looks += 1
        title = "Bills" if self.changes and self.looks > 2 else "Home"
        return PageState(url=SITE + "/", title=title, elements=[Element(id="e1", tag="a")])


def test_wait_for_person_returns_when_the_page_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "PERSON_POLL_S", 0.0)
    monkeypatch.setattr(browser, "PERSON_WAIT_S", 0.2)

    def out(state: PageState, _ctx: ToolContext, note: str) -> ToolOutput:
        return ToolOutput(observation=f"{note}: {state.title}")

    ctx = ToolContext(task_id="t", cancel=CancellationToken())
    moved = _Session(changes=True)
    spec = browser.person_tool(moved, out)  # type: ignore[arg-type]
    args = spec.input_model(say="Click 'Bills' in the left menu")
    assert spec.describe is not None and spec.describe(args)[0].startswith("Your turn: Click")
    assert spec.handler(args, ctx).observation == "the person acted; the page now: Bills"
    still = browser.person_tool(_Session(changes=False), out)  # type: ignore[arg-type]
    assert "did not change" in still.handler(args, ctx).observation
    stopped = CancellationToken()
    stopped.cancel()
    gone = still.handler(args, ToolContext(task_id="t", cancel=stopped))
    assert gone.observation.startswith("Stopped")
