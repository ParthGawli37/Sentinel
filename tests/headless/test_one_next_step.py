"""No list after every reply: one question, "yes" does it (ADR-041; Parth, 24 Dec 2026)."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.history.store import HistoryStore, TaskStatus
from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.services.chat import ChatReply, ChatService, ChatSession
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build, _Yes


def _chat(home: Path, llm: FakeLLM | None = None) -> ChatService:
    _shop(home)
    p = ProjectStore(home).open("shop")
    HistoryStore(p.db, p.log_dir).create_task("task_1", "Check the cart")
    HistoryStore(p.db, p.log_dir).update("task_1", status=TaskStatus.DONE, summary="Looked.")
    for title in ("Total is wrong", "Cart returns 500"):
        FindingStore(p.db).add(
            task_id="task_1", title=title, severity=Severity.HIGH, description="", expected="",
            actual="", url="", evidence_ids=[],
        )  # fmt: skip
    p.close()
    return _build(home, llm or FakeLLM([]), MemoryKeyStore(), [])


def _say(chat: ChatService, session: ChatSession, text: str) -> ChatReply:
    return chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())


def test_picking_a_site_is_a_list_and_opening_it_is_not(tmp_path: Path) -> None:
    chat = _chat(tmp_path)
    session = chat.start()
    assert [o.command for o in chat.welcome(session).options] == ["/open shop", "/demo"]
    opened = _say(chat, session, "/open shop")
    assert opened.options == [] and opened.text.count("Shall I") == 1
    assert "pick" not in opened.text.lower() and "Last run just now finished" in opened.text


def test_opening_it_again_does_not_ask_the_same(tmp_path: Path) -> None:
    chat = _chat(tmp_path)
    first = chat.welcome(chat.start("shop")).next_command
    second = chat.welcome(chat.start("shop")).next_command
    assert first and second and first != second


def test_yes_does_the_step_that_was_offered(tmp_path: Path) -> None:
    chat = _chat(tmp_path)
    session = chat.start("shop")
    session.offered = "/findings"
    assert chat.meant(session, "yes please") == "/findings"
    assert "Total is wrong" in _say(chat, session, "ok, go ahead").text


def test_no_drops_it_and_a_later_yes_means_nothing(tmp_path: Path) -> None:
    chat = _chat(tmp_path)
    session = chat.start("shop")
    chat.welcome(session)
    assert _say(chat, session, "no thanks").text == "OK. What should we do?"
    assert session.offered == "" and chat.meant(session, "yes") == ""


@pytest.mark.parametrize("text", ["yes, but as Tenant", "okay what is a smoke test", "go to bills"])
def test_yes_with_more_words_is_read_as_a_whole(tmp_path: Path, text: str) -> None:
    chat = _chat(tmp_path)
    session = chat.start("shop")
    session.offered = "/findings"
    assert chat.meant(session, text) != "/findings"


def test_the_same_question_is_not_asked_twice_in_a_row(tmp_path: Path) -> None:
    chat = _chat(tmp_path)
    session = chat.start("shop")
    assert _say(chat, session, "fix the bugs").next_command == "/recheck all"
    assert "Shall I" not in _say(chat, session, "fix the bugs").text


@pytest.mark.parametrize("unclear", ["yes", "ok", "no", "what do you mean?"])
def test_the_request_is_kept_when_the_site_question_gets_no_kind(
    tmp_path: Path, unclear: str
) -> None:
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    session = chat.start()
    asked = "test the login page with a wrong password"
    session.pending_site = "https://app.example.test/login"
    session.pending_request = f"/run {asked}"
    again = _say(chat, session, unclear)
    assert again.kind == "site" and asked in again.text
    assert "/run" not in again.text and session.pending_request == f"/run {asked}"
    _say(chat, session, "test the cart instead")  # a new order does replace it
    assert session.pending_request == "test the cart instead"


@pytest.mark.parametrize("kind", ["test", "a test site", "test site", "it is staging"])
def test_the_kind_of_site_in_words_still_works(tmp_path: Path, kind: str) -> None:
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    session = chat.start()
    session.pending_site = "https://app.example.test/login"
    session.pending_request = "test the login page"
    reply = _say(chat, session, kind)
    assert session.pending_site == "" and "test the login page" in reply.text
