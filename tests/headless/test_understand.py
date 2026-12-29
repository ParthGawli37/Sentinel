"""ADR-056: an order gets work, not a talk about what is already known."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel.core.errors import ProviderError
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.ports import ApprovalDecision, ApprovalRequest, RecordingProgressSink
from sentinel.services.chat import ChatReply, ChatService
from sentinel.services.documents import DocumentService
from sentinel.services.understand import is_order, learn_all, people_said
from sentinel.tools.common import WorkflowArgs
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.knowledge import KnowledgeStore, NavItem, Workflow
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import SITE, _build

# What Parth typed on 25 Dec 2026; it was answered from the records.
LEARN = "learn every thing about this site how it works and how people use this"
TALK = "This is a shop. The menu has Cart and Orders. What would you like to explore first?"


class _Ask:
    def __init__(self, yes: bool = True) -> None:
        self.asked: list[tuple[str, str]] = []
        self._yes = yes

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append((request.action, request.target))
        return ApprovalDecision.ALLOW if self._yes else ApprovalDecision.DENY


def _say(chat: ChatService, text: str, approvals: _Ask) -> ChatReply:
    return chat.turn(chat.start("shop"), text, approvals=approvals, sink=RecordingProgressSink())


def _learned(home: Path, *done: str, left: tuple[str, ...] = ()) -> None:
    project = ProjectStore(home).open("shop")
    store = KnowledgeStore(project.db)
    store.save_navigation([NavItem(label=x) for x in (*done, *left, "Logout")])
    for name in done:
        store.tick(name)
    project.close()


def _visit(module: str) -> list[object]:
    return [
        "plan",
        call("browser_open", url=f"{SITE}/{module.lower()}"),
        call("save_workflow", module=module, purpose=f"Manage {module}", steps=["Open", "Search"]),
        call("finish", summary="Done.", passed=True),
    ]


@pytest.mark.parametrize(
    ("text", "order", "whole"),
    [
        (LEARN, True, True),
        ("lern everthing about the site", True, True),
        ("can you study all modules?", True, True),
        ("I want you to understand how this website works", True, True),
        ("learn the Bills module", True, False),
        ("learn everything and write test cases", True, False),
        ("explore login, then cart", True, False),
        ("do smoke testing", True, False),
        ("regression testing on bills", True, False),
        ("wirte test cases for bills", True, False),
        ("tset the login page", True, False),
        ("go through every page and find bugs", True, False),
        ("what is smoke testing", False, False),
        ("how does this site work", False, False),
        ("explain regression testing", False, False),
        ("is the site working?", False, False),
        ("don't test Parking", False, False),
        ("we release on Friday", False, False),
        ("the bills page is slow", False, False),
    ],
)
def test_orders_and_talk_are_told_apart(text: str, order: bool, whole: bool) -> None:
    assert (is_order(text), learn_all(text)) == (order, whole)


def test_learn_everything_goes_and_looks_without_asking_the_chat_model(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, "Cart", left=("Orders",))
    seen: list[str] = []
    ask = _Ask()
    chat = _build(tmp_path, FakeLLM(_visit("Orders")), MemoryKeyStore(), seen)  # type: ignore[arg-type]
    reply = _say(chat, LEARN, ask)
    assert len(ask.asked) == 1 and "the 1 of 2 menu pages I have not learned" in ask.asked[0][1]
    assert reply.kind == "explore" and len(seen) == 1
    assert "- Orders: Manage Orders. Steps: Open, then Search." in reply.text
    assert "Site guide" in reply.text


def test_what_was_learned_before_is_learned_again_when_asked(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, "Cart", "Orders")
    seen: list[str] = []
    llm = FakeLLM([*_visit("Cart"), *_visit("Orders")])  # type: ignore[list-item]
    ask = _Ask()
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), seen), LEARN, ask)
    assert "again from the top" in ask.asked[0][1]
    assert len(seen) == 2 and "(2 this time)" in reply.text


def test_a_no_leaves_what_was_learned_as_it_is(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, "Cart")
    _say(_build(tmp_path, FakeLLM([]), MemoryKeyStore(), []), LEARN, _Ask(yes=False))
    project = ProjectStore(tmp_path).open("shop")
    assert KnowledgeStore(project.db).progress() == (2, 2)
    project.close()


def test_one_module_is_learned_again_and_the_others_are_left(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, "Cart", "Orders")
    seen: list[str] = []
    llm = FakeLLM([json.dumps({"type": "explore", "area": "the Orders module"}), *_visit("Orders")])  # type: ignore[list-item]
    ask = _Ask()
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), seen), "learn the Orders module", ask)
    assert ask.asked[0][1].startswith("Orders.") and len(seen) == 1
    assert "(1 this time)" in reply.text


def test_every_saved_role_is_looked_at_after_the_pages(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, left=("Orders",))
    seen: list[str] = []
    end = call("finish", summary="Seen.", passed=True)
    look = ["plan", call("browser_open", url=SITE + "/admin"), end]
    llm = FakeLLM([*_visit("Orders"), *look, *look])  # type: ignore[list-item]
    chat = _build(tmp_path, llm, MemoryKeyStore(), seen)
    chat.save_login("shop", "a@shop.test", "pass-a-1", "Admin")
    chat.save_login("shop", "t@shop.test", "pass-t-1", "Tenant")
    ask = _Ask()
    reply = _say(chat, LEARN, ask)
    assert "each saved role (Admin, Tenant)" in ask.asked[0][1]
    assert seen == ["Admin", "Admin", "Tenant"]  # no login without a role: Admin's opens the pages
    assert "Who can open what (Admin, Tenant)" in reply.text


def test_one_role_only_says_what_is_not_known(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, left=("Orders",))
    seen: list[str] = []
    chat = _build(tmp_path, FakeLLM(_visit("Orders")), MemoryKeyStore(), seen)  # type: ignore[arg-type]
    chat.save_login("shop", "a@shop.test", "pass-a-1", "Admin")
    reply = _say(chat, LEARN, _Ask())
    assert seen == ["Admin"] and "I learned it as Admin only" in reply.text


@pytest.mark.parametrize(
    ("text", "meant", "asked"),
    [
        ("do smoke testing", {"type": "investigate"}, "look through the site"),
        ("test the cart page", {"type": "task", "instruction": "Open Cart, add, remove"}, "task"),
        ("write negative cases for cart", {"type": "qa", "area": "Cart"}, "write test cases"),
        ("study the Cart module", {"type": "explore", "area": "Cart"}, "learn how people use"),
    ],
)
def test_talk_about_an_order_is_checked_and_becomes_the_work(
    tmp_path: Path, text: str, meant: dict[str, str], asked: str
) -> None:
    _shop(tmp_path)
    llm = FakeLLM([TALK, json.dumps(meant)])
    ask = _Ask(yes=False)
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), []), text, ask)
    assert len(ask.asked) == 1 and asked in ask.asked[0][0]
    assert TALK not in reply.text
    second = str(llm.requests[1])
    assert text in second and "tester" in second


@pytest.mark.parametrize(
    "second",
    ['{"type": "talk"}', "no idea", '{"type": "task"}', '{"type": "command", "command": "/rm"}'],
)
def test_the_talk_stands_when_no_work_was_meant(tmp_path: Path, second: str) -> None:
    _shop(tmp_path)
    ask = _Ask()
    llm = FakeLLM([TALK, second])
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), []), "make it shorter", ask)
    assert reply.text.startswith("This is a shop.") and ask.asked == []


def test_the_talk_stands_when_the_second_model_is_away(tmp_path: Path) -> None:
    class Away(FakeLLM):
        def complete(self, *a: object, **k: object) -> object:  # type: ignore[override]
            raise ProviderError("down")

    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM([TALK]), MemoryKeyStore(), [])
    chat._thinker = lambda _sink: Away([])  # type: ignore[attr-defined]
    reply = _say(chat, "test the cart page", _Ask())
    assert reply.text.startswith("This is a shop.")


def test_a_question_costs_no_second_look(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM([TALK])
    _say(_build(tmp_path, llm, MemoryKeyStore(), []), "how does this site work?", _Ask())
    assert len(llm.requests) == 1


def test_a_role_without_a_login_is_asked_for(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM([json.dumps({"type": "explore", "area": "", "role": "Tenant"})])
    ask = _Ask()
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), []), "learn the site as tenant", ask)
    assert reply.login is not None and reply.login.role == "Tenant" and ask.asked == []


PEOPLE = (
    "we have two customers , the residents who live there and the society staff , "
    "the company staff , and the QA"
)


def test_who_uses_the_app_is_kept_and_every_run_is_told(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, left=("Orders",))
    llm = FakeLLM(["Good to know.", *_visit("Orders")])  # type: ignore[list-item]
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    chat._documents = DocumentService(  # type: ignore[attr-defined]
        tmp_path,
        llm=lambda _s: llm,
        qa=chat._qa,  # type: ignore[attr-defined]
        research=None,
    )
    told = _say(chat, PEOPLE, _Ask())
    assert "who uses the app: we have two customers, the residents" in told.text
    _say(chat, LEARN, _Ask())
    run = str(llm.requests[1])
    assert "Who uses this app" in run and "the society staff" in run


@pytest.mark.parametrize(
    ("text", "tells"),
    [
        (PEOPLE, True),
        ("our users are tenants and guards", True),
        ("the app is used by residents", True),
        ("who are our users?", False),
        ("add three users", False),
        ("the user list is empty", False),
    ],
)
def test_people_said(text: str, tells: bool) -> None:
    assert bool(people_said(text)) == tells


def test_a_named_part_that_is_not_in_the_menu_is_said(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, left=("Societies", "Income"))
    llm = FakeLLM([json.dumps({"type": "explore", "area": "Societies, accounts"})])
    ask = _Ask(yes=False)
    _say(_build(tmp_path, llm, MemoryKeyStore(), []), "understand societies and accounts", ask)
    assert "Societies. Not in the menu I know: accounts" in ask.asked[0][1]


def test_notes_about_the_app_are_kept_with_the_project_and_given_to_runs(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, left=("Orders",))
    about = tmp_path / "my app.md"
    about.write_text("Residents pay; the manager reconciles.", encoding="utf-8")
    llm = FakeLLM(_visit("Orders"))  # type: ignore[arg-type]
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    assert "will use it" in _say(chat, f'"{about}"', _Ask()).text
    _say(chat, LEARN, _Ask())
    assert "the manager reconciles" in str(llm.requests[0])
    missing = _say(chat, str(tmp_path / "none.md"), _Ask())
    assert missing.kind == "error" and "could not read" in missing.text


def test_whose_work_comes_next_is_learned(tmp_path: Path) -> None:
    _shop(tmp_path)
    _learned(tmp_path, left=("Payments",))
    save = call(
        "save_workflow",
        module="Payments",
        purpose="A resident pays the bill",
        handoffs=["The manager reconciles it"],
    )
    llm = FakeLLM(["plan", save, call("finish", summary="Done.", passed=True)])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    assert "Next: The manager reconciles it." in _say(chat, LEARN, _Ask()).text
    project = ProjectStore(tmp_path).open("shop")
    assert "Payments: The manager reconciles it" in KnowledgeStore(project.db).prompt_context()
    project.close()


def test_when_why_and_how_are_kept_for_each_role(tmp_path: Path) -> None:
    _shop(tmp_path)
    project = ProjectStore(tmp_path).open("shop")
    store = KnowledgeStore(project.db)

    def save(role: str, used: str, then: str) -> None:
        flow = Workflow(module="Bills", roles=[role], usage=[f"{role}: {used}"], handoffs=[then])
        store.save_workflow(flow)

    save("Manager", "every month, to raise bills", "The tenant pays")
    save("Tenant", "when a bill arrives, to pay it", "The manager reconciles")
    save("Tenant", "before the due date, to pay it", "The manager reconciles")
    flow = store.workflows()[0]
    assert flow.usage == [
        "Manager: every month, to raise bills",
        "Tenant: before the due date, to pay it",
    ]
    assert flow.roles == ["Manager", "Tenant"]
    assert flow.handoffs == ["The manager reconciles", "The tenant pays"]
    assert "Bills: Tenant: before the due date" in store.prompt_context()
    assert "How each role uses it" in flow.markdown()
    project.close()


@pytest.mark.parametrize(
    "said",
    [
        "learn every single feature, how to use it, when to use it and why, by every role",
        "learn how each role uses every feature",
        "explore the site as every role",
    ],
)
def test_learning_every_feature_for_every_role_is_learning_everything(said: str) -> None:
    assert learn_all(said)


def test_one_line_per_role_sent_as_text_is_not_cut_at_commas() -> None:
    args = WorkflowArgs.model_validate({"module": "Bills", "usage": "Tenant: monthly, to pay"})
    assert args.usage == ["Tenant: monthly, to pay"]
