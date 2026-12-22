"""ADR-043: a number plus the person's own words is one instruction, on any option list."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel.history.cases import CaseStatus, CaseStore, Priority
from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.ports.contracts import ApprovalDecision, ApprovalRequest
from sentinel.services.chat import ChatOption, ChatReply, ChatService, split_pick
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build


class _No:
    """Says no, and keeps what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append((request.action, request.target))
        return ApprovalDecision.DENY


@pytest.mark.parametrize(
    ("text", "picks", "said"),
    [
        ("1, but only as Tenant", [1], "but only as Tenant"),
        ("1 but only as Tenant", [1], "but only as Tenant"),
        ("2 and then export it to Excel", [2], "and then export it to Excel"),
        ("option 2 with an empty amount", [2], "with an empty amount"),
        ("1 and 3, as Tenant", [1, 3], "as Tenant"),
        ("3, What is boundary testing ? explain it", [3], "What is boundary testing ? explain it"),
        ("2 - use the bill 500", [2], "use the bill 500"),
    ],
)
def test_a_number_and_words_are_read_together(text: str, picks: list[int], said: str) -> None:
    assert split_pick(text, 4) == (picks, said)


@pytest.mark.parametrize(
    "text",
    ["5, what is it?", "1. open the site 2. log in", "1, 3", "3", "2 users cannot log in",
     "404 on the bills page", "run 2"],
)  # fmt: skip
def test_other_messages_with_numbers_are_not_picks(text: str) -> None:
    assert split_pick(text, 4) is None


def _case(home: Path) -> str:
    project = ProjectStore(home).open("shop")
    try:
        store = CaseStore(project.db)
        case = store.add(
            title="Bill total", area="Bills", priority=Priority.HIGH,
            steps=["Open Bills", "Read the total"],
            expected="The total is right",
        )  # fmt: skip
        store.set_status(case.id, CaseStatus.APPROVED)
        return case.id
    finally:
        project.close()


def _turn(
    chat: ChatService, option: ChatOption, said: str
) -> tuple[list[tuple[str, str]], list[ChatReply]]:
    no, replies = _No(), list[ChatReply]()
    session = chat.start("shop")
    for step in chat.plan_pick([option], said):
        replies.append(
            chat.turn(
                session, step.text, picked=step.picked, approvals=no, sink=RecordingProgressSink()
            )
        )
    return no.asked, replies


def test_the_option_is_done_changed_by_what_was_added(tmp_path: Path) -> None:
    _shop(tmp_path)
    case = _case(tmp_path)
    task = {"type": "task", "instruction": "Open Bills and read the total", "role": "Tenant"}
    llm = FakeLLM([json.dumps(task)])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    chat.save_login("shop", "t@shop.test", "fake-pass-1", "Tenant")
    asked, _ = _turn(
        chat, ChatOption(label="Run it again", command=f"/runcases {case}"), "but only as Tenant"
    )
    assert asked == [("run this task as Tenant", "Open Bills and read the total")]  # one thing
    sent = str(llm.requests[0][-1].content)
    assert "Run it again" in sent and "but only as Tenant" in sent
    assert "Open Bills" in sent and "The total is right" in sent  # what the option means


def test_an_addition_the_model_ignored_is_not_lost(tmp_path: Path) -> None:
    _shop(tmp_path)
    case = _case(tmp_path)
    llm = FakeLLM([json.dumps({"type": "command", "command": f"/runcases {case}"})])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    chat.save_login("shop", "t@shop.test", "fake-pass-1", "Tenant")
    asked, _ = _turn(
        chat, ChatOption(label="Run it again", command=f"/runcases {case}"), "but only as Tenant"
    )
    ((action, target),) = asked
    assert action == "run this task as Tenant"
    assert "Open Bills" in target and "but only as Tenant" in target


def test_what_comes_after_then_is_a_second_step(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    option = ChatOption(label="Run TC-01 again", command="/runcases TC-01")

    def plan(said: str) -> list[tuple[str, bool]]:
        return [(s.text, bool(s.picked)) for s in chat.plan_pick([option], said)]

    assert plan("and then export it to Excel") == [
        ("/runcases TC-01", False), ("export it to Excel", False),
    ]  # fmt: skip
    assert plan("and export it to Excel") == plan("and then export it to Excel")
    assert plan("as Tenant, then export it to Excel") == [
        ("as Tenant", True), ("export it to Excel", False),
    ]  # fmt: skip
    assert plan("if it fails then stop") == [("if it fails then stop", True)]


def test_a_site_is_opened_before_the_question_about_it(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    steps = chat.plan_pick(
        [ChatOption(label="Open shop", command="/open shop")], "what is boundary testing?"
    )
    assert [(s.text, s.picked) for s in steps] == [
        ("/open shop", []), ("what is boundary testing?", []),
    ]  # fmt: skip


def test_a_declined_first_step_stops_the_rest() -> None:
    assert not ChatReply(kind="task", text="OK, not running it. Tell me what to change.").went_on
    assert not ChatReply(kind="error", text="The model is not reachable").went_on
    assert ChatReply(kind="qa", text="1 of 1 passed").went_on


def test_a_role_added_to_a_site_check_is_kept(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(['{"type": "investigate", "why": "picked"}'])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    for role in ("Admin", "Tenant"):
        chat.save_login("shop", f"{role}@shop.test", "fake-pass-1", role)
    asked: list[str] = []

    def check(*_args: object, role: str = "", **_kwargs: object) -> ChatReply:
        asked.append(role)
        return ChatReply(kind="investigate", text="Works.")

    chat._check = check  # type: ignore[method-assign]
    _turn(chat, ChatOption(label="Check if the site works", command="/investigate"), "as tenant")
    assert asked == ["Tenant"]
