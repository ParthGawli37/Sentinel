"""ADR-045: Sentinel starts nothing the person did not ask for."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.services.chat import ChatReply, ChatService, plain_step
from sentinel.workspace.keys import MemoryKeyStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_pick_and_say import _No
from tests.headless.test_roles_and_guide import SITE, _build, _Yes, call


def _say(chat: ChatService, text: str, approvals: object = None) -> ChatReply:
    return chat.turn(
        chat.start("shop"),
        text,
        approvals=approvals or _Yes(),  # type: ignore[arg-type]
        sink=RecordingProgressSink(),
    )


@pytest.mark.parametrize("url", [SITE + "/", "https://new.test/"])
def test_pasting_a_site_opens_it_and_tests_nothing(tmp_path: Path, url: str) -> None:
    _shop(tmp_path)
    seen: list[str] = []
    llm = FakeLLM([])
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), seen), url)
    assert not reply.ran and seen == [] and llm.requests == []
    assert "I have not tested anything" in reply.text
    assert reply.options[0].command == "/investigate"  # one pick away


def test_the_model_cannot_start_a_check_on_its_own(tmp_path: Path) -> None:
    _shop(tmp_path)
    seen: list[str] = []
    llm = FakeLLM([json.dumps({"type": "investigate", "why": "x"})])
    no = _No()
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), seen), "the site feels slow today", no)
    assert len(no.asked) == 1 and "40 pages" in no.asked[0][1]
    assert not reply.ran and seen == []


def test_one_typed_step_is_done_as_typed(tmp_path: Path) -> None:
    _shop(tmp_path)
    grown = "Open Bills, then test every filter, then create a bill"
    no = _No()
    chat = _build(
        tmp_path,
        FakeLLM([json.dumps({"type": "task", "instruction": grown})]),
        MemoryKeyStore(),
        [],
    )
    _say(chat, "please open the bills page", no)
    assert no.asked == [("do these steps in order", "1. open the bills page")]


def test_a_task_is_limited_by_the_persons_own_words(tmp_path: Path) -> None:
    _shop(tmp_path)
    task = {"type": "task", "instruction": "Open Bills and read the total"}
    llm = FakeLLM([json.dumps(task), "plan", call("finish", summary="500", passed=True), "Ok."])
    _say(_build(tmp_path, llm, MemoryKeyStore(), []), "is the bill total right for A-101")
    told = str(llm.requests[1])
    assert "is the bill total right for A-101" in told and "do only what they ask" in told


@pytest.mark.parametrize(
    ("text", "step"),
    [
        ("open the bills page", "open the bills page"),
        ("pls click Save", "click Save"),
        ("open it again", ""),
        ("open bills?", ""),
        ("the bills page is slow", ""),
    ],
)
def test_plain_step(text: str, step: str) -> None:
    assert plain_step(text) == step
