"""ADR-058: a bigger job is planned and talked over first, then done part by part."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.ports import RecordingProgressSink
from sentinel.services.chat import ChatReply, ChatService, ChatSession, parse_intent
from sentinel.services.plan import changes_plan, load_plan, plan_said
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build
from tests.headless.test_understand import _Ask

ASK = "test the Orders module properly"


def _plan(*steps: str, **more: str) -> str:
    return json.dumps({"type": "plan", "title": "Orders works", "steps": list(steps), **more})


def _part(summary: str, passed: bool = True) -> list[object]:
    return ["plan", call("finish", summary=summary, passed=passed)]


class _Talk:
    """A chat with a scripted model."""

    def __init__(self, home: Path, *replies: object) -> None:
        self.llm = FakeLLM(list(replies))  # type: ignore[arg-type]
        self.chat: ChatService = _build(home, self.llm, MemoryKeyStore(), [])
        self.session: ChatSession = self.chat.start("shop")
        self.ask = _Ask()
        self.sink = RecordingProgressSink()

    def say(self, text: str) -> ChatReply:
        return self.chat.turn(self.session, text, approvals=self.ask, sink=self.sink)


def test_a_bigger_job_is_shown_as_a_plan_and_nothing_runs(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(tmp_path, _plan("Create an order", "Check the total", leave_out="refunds"))
    reply = talk.say(ASK)
    assert "1. Create an order\n2. Check the total" in reply.text
    assert "I leave out: refunds" in reply.text and 'Say "go" to start' in reply.text
    assert not reply.options and not talk.ask.asked and len(talk.llm.requests) == 1


def test_go_does_every_part_with_one_yes_and_reports_from_the_records(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(
        tmp_path,
        _plan("Create an order", "Check the total", leave_out="refunds"),
        *_part("An order can be created."),
        *_part("The total is wrong.", passed=False),
        "Look at the total first.",
    )
    talk.say(ASK)
    reply = talk.say("looks good, go")
    assert not talk.ask.asked  # "go" was the yes
    assert "2 of 2 parts done" in reply.text and "Check the total: problems" in reply.text
    assert "Not covered, as agreed: refunds" in reply.text
    second = talk.llm.requests[3][-1].content
    assert "Do this part now, and only this part: Check the total" in second
    assert "An order can be created." in second and ASK in second
    assert [e.message for e in talk.sink.events if e.kind == "plan.part"] == [
        "Create an order",
        "Check the total",
    ]


def test_the_plan_can_be_questioned_and_changed_before_it_starts(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(
        tmp_path,
        _plan("Create an order", "Check the total"),
        "Because a wrong total costs money.",
        _plan("Check the total", "Check the export"),
        *_part("Fine."),
        *_part("Fine."),
        "Done.",
    )
    talk.say(ASK)
    assert "costs money" in talk.say("why the total?").text
    assert "waiting for the person's go" in talk.llm.requests[1][0].content
    changed = talk.say("skip part 1, open the export and check it too")
    assert "2. Check the export" in changed.text and not talk.ask.asked
    talk.say("go")
    assert "skip part 1" in talk.llm.requests[3][-1].content  # his change is in the limit


def test_a_plan_goes_on_in_a_new_chat_after_the_model_was_away(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(tmp_path, _plan("One", "Two"), *_part("One is fine."), "plan", "", "")
    talk.say(ASK)
    talk.say("go")
    project = ProjectStore(tmp_path).open("shop")
    kept = load_plan(project.root)
    project.close()
    assert kept and [p.open for p in kept.parts] == [False, True]

    later = _Talk(tmp_path, *_part("Two is fine."), "Next.")
    hello = later.chat.welcome(later.session)
    assert "go on with the plan" in hello.text
    reply = later.say("yes")
    assert "2 of 2 parts done" in reply.text and "One is fine." in reply.text
    assert len(later.llm.requests) == 3  # part one was not done again


def test_dropping_and_showing_the_plan(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(tmp_path, _plan("One", "Two"))
    assert "no plan" in talk.say("show the plan").text
    talk.say(ASK)
    assert "2. Two" in talk.say("what is the plan").text
    assert "Dropped" in talk.say("drop the plan").text
    assert "no plan" in talk.say("continue the plan").text


def test_a_plan_of_one_part_is_just_the_job_and_asks_first(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(tmp_path, _plan("Check the total"), *_part("Fine."), "Next.")
    talk.say("test the total on orders")
    assert [target for _, target in talk.ask.asked] == ["Check the total"]


def test_typed_steps_never_become_a_plan(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(tmp_path, *_part("Done."), "Next.")
    talk.say("open the orders page, search Demo, click Export")
    assert "in order" in talk.ask.asked[0][0]


@pytest.mark.parametrize(
    ("text", "waiting", "means"),
    [
        ("go", True, "/plan go"),
        ("ok go ahead", True, "/plan go"),
        ("looks good", True, "/plan go"),
        ("go", False, ""),
        ("ok", True, ""),
        ("go to the orders page", True, ""),
        ("continue the plan", False, "/plan go"),
        ("show me the plan", False, "/plan"),
        ("write the test plan", False, ""),
        ("show the test plan", False, ""),
    ],
)
def test_words_about_the_plan(text: str, waiting: bool, means: str) -> None:
    assert plan_said(text, waiting=waiting) == means


def test_a_change_is_told_from_something_new() -> None:
    assert changes_plan("also check the export") and changes_plan("ok but skip step 2")
    assert not changes_plan("open the orders page") and not changes_plan("/status")


def test_steps_sent_in_other_shapes_are_read() -> None:
    raw = '{"type": "plan", "steps": [{"n": "1", "part": "Check the total"}, "2. Export"]}'
    assert parse_intent(raw).steps == ["Check the total", "Export"]
    assert parse_intent('{"type": "plan", "steps": "1. A\\n2. B"}').steps == ["A", "B"]
