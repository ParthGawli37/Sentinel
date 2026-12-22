"""ADR-037: every job can be asked for in plain words; no /command on screen."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.services.chat import HELP_WORDS
from sentinel.services.words import plain_command
from sentinel.workspace.keys import MemoryKeyStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build, _Yes

FD = "fd_1a2b3c4d5e6f"


@pytest.mark.parametrize(
    ("said", "command"),
    [
        ("help", "/help"),
        ("what can you do?", "/help"),
        ("bye", "/exit"),
        ("what projects do I have", "/projects"),
        ("start the practice site", "/demo"),
        ("how did the last run go", "/status"),
        ("what ran lately?", "/status"),
        (f"{FD} is real", f"/verify {FD}"),
        (f"{FD} is not a bug", f"/reject {FD}"),
        (f"check {FD} again", f"/recheck {FD}"),
        ("what bugs did you find", "/findings"),
        ("make the report", "/report"),
        ("give me the summary page", "/summary"),
        ("show the test cases", "/cases"),
        ("approve them all", "/approve all"),
        ("approve TC-01, TC-02", "/approve TC-01 TC-02"),
        ("run all the cases", "/runall"),
        ("run TC-02 and TC-05", "/runcases TC-02 TC-05"),
        ("what workflows have you learned?", "/workflows"),
        ("what should I test next?", "/suggest"),
        ("which models are you using?", "/models"),
        ("turn on detailed logs", "/debug on"),
        ("show me the logs", "/logs"),
        ("show the technical details", "/details on"),
        ("continue the autopilot run", "/auto resume"),
        ("open shop", "/open shop"),
        ("switch to shop", "/open shop"),
    ],
)
def test_plain_words_name_the_job(said: str, command: str) -> None:
    assert plain_command(said, ["shop", "web"]) == command


@pytest.mark.parametrize(
    "said",
    [
        "open billing",  # not a project: a step in the app, for the model or the steps
        "how do I raise a complaint?",
        "pls check bill generation for A-101 as society manager",
        "open 3 tickboxes link, login, then search Demo",
        "/status",
        "",
    ],
)
def test_other_words_are_left_for_the_rest(said: str) -> None:
    assert plain_command(said, ["shop"]) == ""


def test_words_run_without_the_model_and_help_speaks_in_words(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM([])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("shop")
    sink = RecordingProgressSink()
    assert chat.turn(session, "what bugs did you find?", approvals=_Yes(), sink=sink).text == (
        "No findings yet."
    )
    assert chat.turn(session, "how did the last run go", approvals=_Yes(), sink=sink).text == (
        "No runs yet."
    )
    helped = chat.turn(session, "what can you do?", approvals=_Yes(), sink=sink)
    assert helped.text.startswith("Just tell me in your own words")
    assert not llm.requests  # all matched here, none sent to the model
    examples = HELP_WORDS.replace("C:\\QA", "")  # a Windows path is not a command
    assert not any(w.startswith("/") for w in examples.split())


def test_start_screen_shows_no_commands() -> None:
    from sentinel.interfaces.cli.app import GUIDE

    assert "/" not in GUIDE.replace("[/]", "")
