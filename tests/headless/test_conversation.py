"""ADR-041: relaxed about logins, answers that sound spoken, options that stay on topic."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.core.plain import speakable
from sentinel.history.cases import CaseStore
from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.services.brain import _short  # pyright: ignore[reportPrivateUsage]
from sentinel.services.chat import AnswerStream, ChatReply, ChatService, ChatSession, parse_intent
from sentinel.services.typed_login import find_password, mask_typed_password
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.logins import LoginStore
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import SITE, _build, _Yes

ENOUGH = (
    "I think testing login with the right password is enough. agree? since only already "
    "register people can access the site"
)
BOUNDARY = "what is boundary testing? explain it with the bill amount"
TALK = (
    "Not quite. The right password only proves the door opens.\n"
    "Which one worries you?\n"
    "PICK: Wrong passwords | Locked accounts | Who may log in"
)


def _say(chat: ChatService, session: ChatSession, text: str) -> ChatReply:
    return chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())


def _kept(home: Path, session: ChatSession) -> str:
    project = ProjectStore(home).open("shop")
    try:
        return " ".join(m.text for m in CaseStore(project.db).messages(session.id, 50))
    finally:
        project.close()


def _sent(llm: FakeLLM) -> str:
    return " ".join(str(m.content) for messages in llm.requests for m in messages)


@pytest.mark.parametrize(
    "text",
    [
        ENOUGH,
        "the password is displayed after I log in, is that a bug?",
        "password must be 8 characters",
        "is the password case-sensitive?",
        "the password is required",
        "password reset failed in 2026",
        "login fails with the wrong password abc123",
        "check the pin code 400001 is accepted",
        "should a password be masked in TC-05",
    ],
)
def test_talk_about_passwords_is_only_talk(text: str) -> None:
    assert find_password(text) == ""


@pytest.mark.parametrize(
    ("text", "password"),
    [
        ("my password is hunter-two", "hunter-two"),
        ("user name is someone and password is fake-pass-1", "fake-pass-1"),
        ("log in with password Abc@1234 and open the cart", "Abc@1234"),
        ("pwd - fake-pass-7 and /explore ALL", "fake-pass-7"),
        ("password: sunshine", "sunshine"),
        ("id: 9988776655 pass: 12345678", "12345678"),
        ("password -> Abc@1234", "Abc@1234"),
        ("use someone@shop.test / Abc@1234", "Abc@1234"),
    ],
)
def test_a_real_password_is_found_and_masked(text: str, password: str) -> None:
    assert find_password(text) == password
    assert password not in mask_typed_password(text)


def test_his_login_question_reaches_the_model_and_gets_an_opinion(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM([TALK])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    reply = _say(chat, chat.start("shop"), ENOUGH)
    assert reply.kind == "answer"
    assert reply.text.startswith("Not quite.") and "PICK" not in reply.text
    assert [o.command for o in reply.options] == [
        "Wrong passwords", "Locked accounts", "Who may log in",
    ]  # fmt: skip
    assert ENOUGH in _sent(llm)


def test_a_typed_login_is_saved_and_the_task_goes_on(tmp_path: Path) -> None:
    _shop(tmp_path)
    keys, llm = MemoryKeyStore(), FakeLLM(["The cart is fine."])
    chat = _build(tmp_path, llm, keys, [])
    chat.save_login("shop", "old@shop.test", "fake-pass-0", "Tenant")
    session = chat.start("shop")
    reply = _say(
        chat, session,
        "as tenant user name is new@shop.test and password is fake-pass-1, tell me about the cart",
    )  # fmt: skip
    saved = LoginStore(keys).get("shop", "Tenant")
    assert saved is not None and (saved.username, saved.password) == (
        "new@shop.test", "fake-pass-1",
    )  # fmt: skip
    assert reply.text == "Saved the Tenant login for new@shop.test.\nThe cart is fine."
    assert "tell me about the cart" in _sent(llm)
    for place in (_sent(llm), _kept(tmp_path, session), reply.text):
        assert "fake-pass-1" not in place and "don't" not in reply.text


def test_a_password_alone_asks_only_for_the_user_name(tmp_path: Path) -> None:
    _shop(tmp_path)
    keys, llm = MemoryKeyStore(), FakeLLM([])
    chat = _build(tmp_path, llm, keys, [])
    session = chat.start("shop")
    asked = _say(chat, session, "the password is fake-pass-2")
    assert asked.kind == "answer" and asked.text == "Got it. Which user name goes with it?"
    done = _say(chat, session, "someone")
    assert done.text == "Saved the login for someone."
    saved = LoginStore(keys).get("shop")
    assert saved is not None and saved.password == "fake-pass-2"  # noqa: S105
    assert llm.requests == [] and "fake-pass-2" not in _kept(tmp_path, session)


def test_the_task_waits_for_the_user_name_and_then_runs(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["Looks fine."])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("shop")
    _say(chat, session, "password is fake-pass-2, tell me about the cart")
    done = _say(chat, session, "someone")
    assert done.text == "Saved the login for someone.\nLooks fine."
    assert "tell me about the cart" in _sent(llm)


def test_a_new_password_updates_the_one_saved_login(tmp_path: Path) -> None:
    _shop(tmp_path)
    keys = MemoryKeyStore()
    chat = _build(tmp_path, FakeLLM([]), keys, [])
    chat.save_login("shop", "someone", "fake-pass-1")
    session = chat.start("shop")
    assert _say(chat, session, "the password is fake-pass-2").text == "Saved the login for someone."
    saved = LoginStore(keys).get("shop")
    assert saved is not None and saved.password == "fake-pass-2"  # noqa: S105


def test_the_saved_password_in_a_sentence_is_hidden_and_the_work_goes_on(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["Trying it."])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    chat.save_login("shop", "someone", "fake-pass-8")
    session = chat.start("shop")
    assert _say(chat, session, "why does fake-pass-8 fail on the form").text == "Trying it."
    assert "fake-pass-8" not in _sent(llm) + _kept(tmp_path, session)


def test_a_table_is_read_out_as_lines() -> None:
    table = (
        "## Boundary testing\n**Edges** break first.\n"
        "| Amount | Expect |\n|---|---|\n| 0 | rejected |\n| 1 | saved |\nTry it."
    )
    spoken = "Boundary testing:\nEdges break first.\n0: rejected\n1: saved\nTry it."
    assert speakable(table) == spoken
    shown: list[str] = []
    live = AnswerStream(shown.append)
    for ch in table + "\nPICK: Quiz me | Write the cases":
        live.feed(ch)
    live.finish()
    assert "".join(shown) == spoken


def test_no_piece_of_a_job_is_shown_while_writing() -> None:
    shown: list[str] = []
    live = AnswerStream(shown.append)
    for ch in 'Sure.\n{"type": "task", "instruction": "Open the cart"}':
        live.feed(ch)
    live.finish()
    assert "".join(shown).strip() == "Sure."


def test_the_pick_line_becomes_choices() -> None:
    got = parse_intent("An edge is where bugs live.\n\n**PICK:** Quiz me | /forget all | Show me")
    assert got.text == "An edge is where bugs live."
    assert [o.command for o in got.options] == ["Quiz me", "Show me"]


def test_no_options_are_added_to_an_answer(tmp_path: Path) -> None:
    _shop(tmp_path)
    project = ProjectStore(tmp_path).open("shop")
    FindingStore(project.db).add(
        task_id="task_1", title="Onboarding returns 500", severity=Severity.HIGH, description="d",
        expected="e", actual="a", url=SITE, evidence_ids=[],
    )  # fmt: skip
    project.close()
    chat = _build(tmp_path, FakeLLM(["Edges break first."]), MemoryKeyStore(), [])
    assert _say(chat, chat.start("shop"), BOUNDARY).options == []


def test_the_same_picks_are_not_offered_twice(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM([TALK, TALK]), MemoryKeyStore(), [])
    session = chat.start("shop")
    assert len(_say(chat, session, ENOUGH).options) == 3
    assert _say(chat, session, "hm, say more").options == []


def test_the_voice_and_no_invented_limits_come_last_in_the_prompt(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM([TALK])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    _say(chat, chat.start("shop"), BOUNDARY)
    system = str(llm.requests[0][0].content)
    tail = system[-3500:]
    assert "Never\ninvent a number" in tail and "No tables" in tail and "PICK:" in tail


def test_a_long_reason_is_cut_between_words() -> None:
    assert _short("Onboard society with missing fields", 24) == "Onboard society with..."


def test_it_is_told_never_to_hide_behind_the_project(tmp_path: Path) -> None:
    _shop(tmp_path)
    system = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), []).context("shop")
    assert "Never say you are limited to this\nproject" in system
