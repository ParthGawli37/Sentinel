"""ADR-050: replies carry boxes and tables as plain data; the text says the same."""

from __future__ import annotations

from pathlib import Path

from sentinel.history.cases import CaseStatus, CaseStore, Priority
from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.reporting.findings import FindingStore, Severity, Verification
from sentinel.services.chat import ChatReply
from sentinel.services.view import Tone, View
from sentinel.workspace import ProjectStore
from sentinel.workspace.keys import MemoryKeyStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build, _Yes, call


def test_around_keeps_what_was_added_to_the_text() -> None:
    view = View(text="2 bugs\n- one")
    assert view.around("Saved.\n2 bugs\n- one\nNext: fix it") == ("Saved.", "Next: fix it")
    assert view.around("something else") is None and View(text="").around("x") is None


def _view(reply: ChatReply) -> View:
    assert reply.view is not None and reply.view.around(reply.text) is not None
    return reply.view


def test_the_bug_list_is_a_table_worst_first(tmp_path: Path) -> None:
    _shop(tmp_path)
    store = FindingStore(ProjectStore(tmp_path).open("shop").db)
    for title, level in (("Typo in a heading", Severity.LOW), ("Nobody can log in", Severity.HIGH),
                         ("Not a problem", Severity.LOW)):  # fmt: skip
        store.add(task_id="t", title=title, severity=level, description="", expected="",
                  actual=title, url=f"https://shop.test/{len(title)}", evidence_ids=[])  # fmt: skip
    store.set_status("BUG-02", Verification.VERIFIED, "seen")
    store.set_status("BUG-03", Verification.REJECTED, "fine")
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    session = chat.start("shop")

    def say(text: str) -> ChatReply:
        return chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())

    view = _view(say("what bugs did you find"))
    assert [[c.text for c in row] for row in view.rows] == [
        ["BUG-02", "High", "Nobody can log in", "real"],
        ["BUG-01", "Low", "Typo in a heading", "not yet"],
    ]
    assert view.rows[0][1].tone is Tone.BAD and "2 open bugs" in view.lead
    assert "rejected" in view.after
    at = chat.standing(session)
    assert (at.project, at.site, at.role, at.open_bugs) == ("shop", "test site", "", 2)
    assert chat.standing(chat.start()).project == ""

    box = _view(chat.welcome(session))
    assert box.first_only and box.facts[0].name == "Project"
    assert box.facts[-3].value.text == "2 bugs (1 not checked yet)"
    assert box.facts[-2].name == "Next" and box.facts[-2].value.text.endswith("?")


def test_cases_and_a_run_as_tables(tmp_path: Path) -> None:
    _shop(tmp_path)
    CaseStore(ProjectStore(tmp_path).open("shop").db).add(
        title="Cart total", area="Cart", priority=Priority.HIGH, steps=["Open the cart"],
        expected="A total", status=CaseStatus.APPROVED,
    )  # fmt: skip
    llm = FakeLLM(["plan", call("finish", summary="The total is empty", passed=False)])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("shop")

    def say(text: str) -> ChatReply:
        return chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())

    listed = _view(say("show the test cases"))
    assert [c.text for c in listed.rows[0]] == ["TC-01", "High", "Cart total", "approved"]
    steps = say("show the steps")
    assert steps.view is None and "1. Open the cart" in steps.text

    run = _view(say("run TC-01"))
    assert run.title == "Test run finished" and run.counts[0].text == "1 failed"
    assert "The total is empty" in run.rows[0][2].note
    assert [f.name for f in run.facts] == ["Report", "Excel"]
