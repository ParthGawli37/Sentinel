"""ADR-047: "login as super admin" uses the login saved for that role, and stays with it."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.services.chat import ChatReply, ChatService, ChatSession
from sentinel.workspace.keys import MemoryKeyStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_pick_and_say import _No
from tests.headless.test_roles_and_guide import SITE, _build, _Yes, call


def _chat(home: Path, runs: int = 0) -> tuple[ChatService, list[str], FakeLLM]:
    _shop(home)
    seen: list[str] = []
    script: list[object] = []
    for _ in range(runs):
        script += [
            "plan",
            call("browser_open", url=SITE + "/"),
            call("finish", summary="In.", passed=True),
            "Ok.",
        ]
    llm = FakeLLM(script)  # type: ignore[arg-type]
    chat = _build(home, llm, MemoryKeyStore(), seen)
    for role in ("Super Admin", "Admin", "Society Manager"):
        chat.save_login("shop", f"{role.split()[0].lower()}@shop.test", "pw-12345", role)
    return chat, seen, llm


def _say(chat: ChatService, session: ChatSession, text: str, who: object = None) -> ChatReply:
    return chat.turn(
        session, text, approvals=who or _Yes(), sink=RecordingProgressSink()  # type: ignore[arg-type]
    )  # fmt: skip


@pytest.mark.parametrize(
    ("said", "role"),
    [
        ("login as super admin", "Super Admin"),
        ("log in as the society manager", "Society Manager"),
        ("please sign in as Admin", "Admin"),
        ("can you login as super admin?", "Super Admin"),
        ("login with society manager account", "Society Manager"),
        ("use the super admin login", "Super Admin"),
        ("switch to society manager", "Society Manager"),
    ],
)
def test_the_named_roles_saved_login_is_picked_without_the_model(
    tmp_path: Path, said: str, role: str
) -> None:
    chat, seen, llm = _chat(tmp_path)
    no = _No()
    _say(chat, chat.start("shop"), said, no)
    assert no.asked == [
        (f"do these steps in order as {role}", "1. Log in with the saved test login")
    ]
    assert seen == [] and llm.requests == []


def test_later_work_stays_with_that_role_until_another_is_named(tmp_path: Path) -> None:
    chat, seen, _ = _chat(tmp_path, runs=4)
    session = chat.start("shop")
    for said in (
        "login as super admin",
        "open the bills page then select June",
        "login as society manager then open the bills page",
        "open the bills page then select July",
    ):
        _say(chat, session, said)
    assert seen == ["Super Admin", "Super Admin", "Society Manager", "Society Manager"]
    assert session.acting == "Society Manager"
    session.project = "other"
    assert session.acting == ""  # a role belongs to one site


@pytest.mark.parametrize("said", ["login as tenant", "login as tenant then open the bills page"])
def test_a_role_with_no_login_is_asked_for_then_the_work_goes_on(tmp_path: Path, said: str) -> None:
    chat, seen, _ = _chat(tmp_path)
    reply = _say(chat, chat.start("shop"), said)
    assert seen == []  # never quietly with somebody else's login
    assert "No login is saved for Tenant" in reply.text and "Society Manager" in reply.text
    assert reply.login is not None
    assert (reply.login.role, reply.login.then) == ("Tenant", said)


def test_two_roles_in_one_message_are_not_mixed_up(tmp_path: Path) -> None:
    chat, seen, _ = _chat(tmp_path)
    reply = _say(
        chat,
        chat.start("shop"),
        "login as super admin, open bills, then login as society manager and open bills",
    )
    assert "one message for each role" in reply.text and seen == []


@pytest.mark.parametrize("said", ["login as an invalid user", "login page looks odd to me"])
def test_other_login_messages_still_go_to_the_model(tmp_path: Path, said: str) -> None:
    _, _, _ = _chat(tmp_path)
    llm = FakeLLM(['{"type": "answer", "text": "ok"}'])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    _say(chat, chat.start("shop"), said)
    assert len(llm.requests) == 1
