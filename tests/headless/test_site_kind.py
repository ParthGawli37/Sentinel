"""What kind of site it is decides what Sentinel may do there, so only a real answer sets it."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import RecordingProgressSink
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_investigate import SITE, _build, _Yes

STEPS = "open the login page, type a wrong password and check an error is shown"


@pytest.mark.parametrize(
    "said",
    [
        "export the test cases to excel",
        "show me the test cases",
        "do a full QA pass of login",
        "check the orders on my account",
        "what is dev testing?",
    ],
)
def test_a_request_is_not_an_answer_to_what_kind_of_site(tmp_path: Path, said: str) -> None:
    chat, _ = _build(tmp_path, FakeLLM([]))
    session = chat.start()
    sink = RecordingProgressSink()
    chat.turn(session, SITE, approvals=_Yes(), sink=sink)
    chat.turn(session, "/qa cart", approvals=_Yes(), sink=sink)
    chat.turn(session, said, approvals=_Yes(), sink=sink)
    assert session.pending_site  # still open
    assert not ProjectStore(tmp_path).get("shop").targets[0].kind_confirmed


@pytest.mark.parametrize(
    "said", ["test", "it's a test site", "for testing only", "qa", "this is our dev server", "uat"]
)
def test_a_test_site_can_be_named_in_words(tmp_path: Path, said: str) -> None:
    chat, _ = _build(tmp_path, FakeLLM([]))
    session = chat.start()
    sink = RecordingProgressSink()
    chat.turn(session, SITE, approvals=_Yes(), sink=sink)
    chat.turn(session, "/qa cart", approvals=_Yes(), sink=sink)
    chat.turn(session, said, approvals=_Yes(), sink=sink)
    target = ProjectStore(tmp_path).get("shop").targets[0]
    assert target.kind_confirmed and target.env is EnvClass.STAGING


@pytest.mark.parametrize("terminal", [False, True])
def test_steps_read_back_and_agreed_to_are_not_asked_twice(tmp_path: Path, terminal: bool) -> None:
    done = call("finish", summary="An error is shown.", passed=True)
    chat, _ = _build(tmp_path, FakeLLM(["plan", done, "Next.", "plan", done, "Next."]))
    session = chat.start()
    sink = RecordingProgressSink()
    yes = _Yes()
    chat.turn(session, SITE, approvals=yes, sink=sink)
    chat.turn(session, STEPS, approvals=yes, sink=sink)
    asked = chat.turn(session, "it's a test site", approvals=yes, sink=sink)
    assert STEPS in asked.text and 'Say "yes"' in asked.text
    said = chat.meant(session, "yes") if terminal else "yes"  # the terminal looks it up first
    ran = chat.turn(session, said, approvals=yes, sink=sink)
    assert "An error is shown." in ran.text and not yes.asked
    chat.turn(session, STEPS, approvals=yes, sink=sink)  # typed again: the usual one yes
    assert len(yes.asked) == 1
