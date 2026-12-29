"""ADR-057: the QA know-how is written down, picked by code and given to the models."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sentinel.analysis.case_review import review_prompt
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.playbooks import MAX_CHARS, Playbooks
from sentinel.ports import RecordingProgressSink
from sentinel.services.chat import ChatService
from sentinel.services.typeahead import spelled_right
from sentinel.workspace.keys import MemoryKeyStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build
from tests.headless.test_understand import _Ask, _say

CHANGES = """Changes in today's build:
1. Update the invoice page
2. Add a discount field to orders
3. Remove the old report
what should I test first?"""


def _chat(home: Path, llm: FakeLLM) -> ChatService:
    return _build(home, llm, MemoryKeyStore(), [])


def _system(llm: FakeLLM, at: int = 0) -> str:
    return llm.requests[at][0].content


def test_the_library_is_complete_and_short() -> None:
    books = Playbooks().all()
    assert len(books) == 27
    for book in books:
        assert book.title and len(book.when) >= 5, book.name
        assert len(book.body) < MAX_CHARS and len(book.body.split()) <= 320, book.name
        assert book.body.isascii(), book.name  # shown as typed on every Windows console


@pytest.mark.parametrize(
    ("text", "name"),
    [
        (CHANGES, "what-first"),
        ("todays build has a new discount field, what do i test first", "what-first"),
        ("write a bug report: save does nothing when discount is 100", "bug-report"),
        ("what severity is this, the total is wrong by 1 rupee", "bug-report"),
        ("give me boundary values for age 18 to 60", "test-design"),
        ("what should i retest after the login fix", "retest-regression"),
        ("which cases for regression", "retest-regression"),
        ("find some bugs in the orders page", "exploratory"),
        ("do exploratory testing of orders", "exploratory"),
        ("what is a tenant able to do, check permissions", "roles"),
        ("write test cases for orders", "test-cases"),
        ("do smoke testing", "smoke"),
        ("write my daily status report", "test-report"),
        ("can we release tomorrow", "test-report"),
        ("review these acceptance criteria", "requirement-review"),
        ("this bug sometimes fails, i cannot reproduce it", "find-cause"),
        ("which of these should we automate", "automation"),
        ("what does status code 422 mean", "api"),
        ("i dont understand equivalence, explain in simple words", "explain"),
        ("explain what this code does", "read-code"),
        ("write a selenium test for the login page", "write-code"),
        ("i am getting error: stack trace NoSuchElementException", "debug-code"),
        ("review this code please", "review-code"),
        ("how do i undo my last commit in git", "git"),
        ("python is not recognized in cmd", "commands"),
        ("write a query to find duplicate orders in the database", "sql-data"),
        ("write a message to the developer about BUG-02", "messages"),
        ("should we use selenium or playwright, which is better", "decide"),
    ],
)
def test_the_right_playbook_is_picked(text: str, name: str) -> None:
    assert Playbooks().pick(spelled_right(text))[0].name == name


@pytest.mark.parametrize(
    "text",
    ["hello", "open the bills page", "the bills page is slow", "we release on Friday", "yes"],
)
def test_small_talk_and_plain_steps_load_nothing(text: str) -> None:
    assert Playbooks().pick(text) == []


def test_a_change_list_is_answered_with_the_method_and_starts_no_run(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["Smoke first: log in.\n1. Discount field: new, and it is money."])
    ask = _Ask()
    reply = _say(_chat(tmp_path, llm), CHANGES, ask)
    assert "Discount field" in reply.text and not ask.asked
    assert "## What to test first" in _system(llm) and "never what to do" in _system(llm)


def test_a_bug_report_is_written_at_once_without_a_second_look(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["Title: Orders: Save does nothing\nSeverity: High"])
    ask = _Ask()
    reply = _say(_chat(tmp_path, llm), "write a bug report: save does nothing", ask)
    assert reply.text.startswith("Title: Orders") and len(llm.requests) == 1 and not ask.asked


def test_small_talk_gets_the_names_only(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["Hello."])
    _say(_chat(tmp_path, llm), "hello", _Ask())
    assert "Bug reports and severity" in _system(llm)  # it can say what it knows
    assert "Shape of the answer" not in _system(llm)


def test_a_run_follows_the_playbook_but_the_task_stays_the_limit(tmp_path: Path) -> None:
    _shop(tmp_path)
    task = json.dumps({"type": "task", "instruction": "Look for defects on Orders"})
    llm = FakeLLM([task, "plan", call("finish", summary="Done.", passed=True), "Next."])
    chat = _chat(tmp_path, llm)
    sink = RecordingProgressSink()
    chat.turn(chat.start("shop"), "find bugs in the orders page", approvals=_Ask(), sink=sink)
    given = llm.requests[1][-1].content
    assert "## Exploratory testing" in given and "stay inside the task" in given
    assert "Those words are the limit" in given
    assert [e.message for e in sink.events if e.kind == "task.playbook"] == ["Exploratory testing"]


def test_typed_steps_are_done_as_typed_without_a_playbook(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["plan", call("finish", summary="Done.", passed=True), "Next."])
    _say(_chat(tmp_path, llm), "open the orders page, search smoke test, open the form", _Ask())
    assert "playbook" not in llm.requests[0][-1].content


def test_writing_cases_always_follows_the_case_playbooks(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["plan", call("finish", summary="None.", passed=True)])
    _say(_chat(tmp_path, llm), "/qa permissions of each role", _Ask())
    given = llm.requests[0][-1].content
    for title in ("Writing test cases", "Test design", "Role and permission checks"):
        assert f"## {title}" in given


def test_a_review_judges_cases_by_the_playbook() -> None:
    assert "Judge them by this:\nOne case" in review_prompt([], [], "One case")
    assert "Judge them" not in review_prompt([], [])


def test_the_person_teaches_a_playbook(tmp_path: Path) -> None:
    _shop(tmp_path)
    mine = tmp_path / "parking-checks.md"
    mine.write_text("1. Count the free places first.", encoding="utf-8")
    llm = FakeLLM(["Count first."])
    chat = _chat(tmp_path, llm)
    said = _say(chat, f"{mine} is a playbook", _Ask())
    assert 'I learned "Parking checks"' in said.text and not llm.requests
    _say(chat, "how do I do the parking checks?", _Ask())
    assert "Count the free places first." in _system(llm)


def test_an_own_file_replaces_the_built_in_one_and_a_bad_one_is_skipped(tmp_path: Path) -> None:
    folder = tmp_path / "playbooks"
    folder.mkdir()
    (folder / "smoke.md").write_text("---\ntitle: Mine\nwhen: smoke\n---\nMy way.", "utf-8")
    (folder / "empty.md").write_text("---\ntitle: Nothing\n---\n", "utf-8")
    books = Playbooks(tmp_path)
    assert [b.title for b in books.pick("smoke test")] == ["Mine"]
    assert len(books.all()) == 27
