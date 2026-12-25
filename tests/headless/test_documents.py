"""ADR-052: notes from the talk, and a test plan written from them and the records."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from docx import Document

from sentinel.core.errors import ProviderError
from sentinel.history.cases import CaseStore, Priority, RunStatus
from sentinel.history.discussion import DiscussionStore, NoteState, Topic
from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.chat import AnswerStream, ChatReply, ChatService, ChatSession, parse_intent
from sentinel.services.documents import DocumentService, tells_something
from sentinel.services.grounding import carried_by, rests_on
from sentinel.services.qa import QAService
from sentinel.services.research import ResearchService
from sentinel.services.waiting import still_waiting
from sentinel.services.words import plan_command
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import SITE, _build, _Yes

RELEASE = "release is on friday, only bills and visitors changed. seniors care most about payments"
NOTED = (
    "Then Bills gets tested first and hardest. Is the mobile app in this release too?\n"
    "NOTE: schedule | Release on Friday\n"
    "NOTE: in_scope | Bills, Visitors\n"
    "NOTE: risk | Payments matter most to the seniors"
)
NOTHING = '{"notes": []}'
WORDING = json.dumps(
    {
        "purpose": [
            {"text": "This plan covers Bills and Visitors for the Friday release.",
             "from": ["N1", "N2"]},
        ],
        "approach": [
            {"text": "Bills is tested first, because payments matter most.", "from": ["N2", "N3"]},
            {"text": "Each amount field is tested at its boundary values.", "from": ["M"]},
            {"text": "Tests run on Chrome and Firefox.", "from": ["M"]},
            {"text": "All 250 cases are run twice.", "from": ["R"]},
            {"text": "Login was tested and passed.", "from": ["R"]},
            {"text": "Security is checked by an outside team.", "from": ["N99"]},
        ],
        "risks": [{"note": "N3", "text": "Payments are tested with wrong amounts too.",
                   "from": ["N3", "M"]}],
    }
)  # fmt: skip


def _chat(home: Path, llm: FakeLLM, research: ResearchService | None = None) -> ChatService:
    _shop(home)
    chat = _build(home, llm, MemoryKeyStore(), [])
    chat._documents = DocumentService(  # pyright: ignore[reportPrivateUsage]
        home,
        llm=lambda _sink: llm,
        qa=chat._qa,  # pyright: ignore[reportPrivateUsage]
        research=research,
    )
    return chat


def _say(chat: ChatService, session: ChatSession, text: str) -> ChatReply:
    return chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())


def _notes(home: Path) -> list[str]:
    p = ProjectStore(home).open("shop")
    try:
        return [f"{n.topic.value}: {n.text}" for n in DiscussionStore(p.db).notes()]
    finally:
        p.close()


def _doc(home: Path, name: str = "shop-test-plan.docx") -> str:
    p = ProjectStore(home).open("shop")
    path = p.root / "reports" / name
    p.close()
    doc = Document(str(path))
    lines = [x.text for x in doc.paragraphs]
    lines += [c.text for t in doc.tables for r in t.rows for c in r.cells]
    text = "\n".join(lines)
    assert "{{" not in text
    return text


def test_talk_is_noted_and_shown_in_one_line(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([NOTED]))
    reply = _say(chat, chat.start("shop"), RELEASE)
    assert reply.text == (
        "Then Bills gets tested first and hardest. Is the mobile app in this release too?\n\n"
        "Noted: dates: Release on Friday · in scope: Bills, Visitors · "
        "risk: Payments matter most to the seniors"
    )
    assert "NOTE" not in reply.text


def test_the_talk_becomes_a_test_plan(tmp_path: Path) -> None:
    llm = FakeLLM(
        [
            NOTED,
            "Good.\nNOTE: out_of_scope | Mobile app",
            NOTHING,  # reading the talk again finds nothing new
            json.dumps(
                {"notes": [
                    {"from": 7, "topic": "approver", "text": "Meera"},
                    {"from": 7, "topic": "exit", "text": "No open high bugs"},
                ]}
            ),
            WORDING,
        ]
    )  # fmt: skip
    chat = _chat(tmp_path, llm)
    session = chat.start("shop")
    _say(chat, session, RELEASE)
    _say(chat, session, "no, only web. mobile is not in it")
    asked = _say(chat, session, "write the test plan")
    assert "Who approves this plan?" in asked.text and "What must pass" in asked.text
    assert "Which parts of the app" not in asked.text  # he said that already
    assert asked.text.count("?") == 3
    done = _say(chat, session, "Meera approves. no open high bugs")
    assert "version 1" in done.text and "shop-test-plan.docx" in done.text
    assert "browsers and devices to test on" in done.text

    text = _doc(tmp_path)
    for there in (
        "Bills, Visitors", "Mobile app", "Meera", "No open high bugs", "To be confirmed",
        "This plan covers Bills and Visitors", "Each amount field is tested at its boundary",
        "Payments are tested with wrong amounts too.", SITE, "Release on Friday (said on ",
    ):  # fmt: skip
        assert there in text, there
    # Nothing the model made up: a browser, a number, a result, a note that does not exist.
    for made_up in ("Chrome", "250", "Login was tested", "outside team"):
        assert made_up not in text, made_up


def test_just_write_it_asks_nothing_and_confirms_nothing_itself(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([NOTHING, "not json at all"]))
    reply = _say(chat, chat.start("shop"), "just write the test plan")
    assert "version 1" in reply.text and "standard sentences" in reply.text
    text = _doc(tmp_path)
    assert "In scope" in text and text.count("To be confirmed") >= 5
    assert "Suggested, to be confirmed" in text
    p = ProjectStore(tmp_path).open("shop")
    doc = Document(str(p.root / "reports" / "shop-test-plan.docx"))
    p.close()
    lit = [
        r.text for t in doc.tables for row in t.rows for c in row.cells for x in c.paragraphs
        for r in x.runs if r.font.highlight_color is not None
    ]  # fmt: skip
    assert lit and all("be confirmed" in r for r in lit if r)


def test_a_correction_replaces_the_note(tmp_path: Path) -> None:
    llm = FakeLLM([NOTED, "Monday then.\nNOTE: schedule | Release on Monday"])
    chat = _chat(tmp_path, llm)
    session = chat.start("shop")
    _say(chat, session, RELEASE)
    _say(chat, session, "no, it's monday")
    assert "schedule: Release on Monday" in _notes(tmp_path)
    assert "schedule: Release on Friday" not in _notes(tmp_path)


def test_forgotten_stays_forgotten_when_the_talk_is_read_again(tmp_path: Path) -> None:
    again = json.dumps(
        {"notes": [{"from": 1, "topic": "schedule", "text": "Release friday"},
                   {"from": 1, "topic": "in_scope", "text": "Bills, Visitors"}]}
    )  # fmt: skip
    chat = _chat(tmp_path, FakeLLM([NOTED, again, WORDING]))
    session = chat.start("shop")
    _say(chat, session, RELEASE)
    gone = _say(chat, session, "forget that")
    assert "Release on Friday" in gone.text and _notes(tmp_path) == []
    _say(chat, session, "just write the test plan")
    assert _notes(tmp_path) == []


def test_notes_can_be_listed_and_one_dropped(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([NOTED]))
    session = chat.start("shop")
    assert "Nothing yet" in _say(chat, session, "what have you noted?").text
    _say(chat, session, RELEASE)
    shown = _say(chat, session, "what have you noted?").text
    assert "2. in scope: Bills, Visitors" in shown and "release is on friday" in shown
    _say(chat, session, "forget note 2")
    assert not any("Bills" in n for n in _notes(tmp_path))
    assert "no such note" in _say(chat, session, "forget note 2").text


def test_a_changed_scope_makes_a_new_version(tmp_path: Path) -> None:
    change = json.dumps(
        {"notes": [{"from": 5, "topic": "in_scope", "text": "Bills", "replaces": [2]}]}
    )
    chat = _chat(tmp_path, FakeLLM([NOTED, NOTHING, WORDING, change, WORDING, NOTHING]))
    session = chat.start("shop")
    _say(chat, session, RELEASE)
    _say(chat, session, "just write the test plan")
    reply = _say(chat, session, "change the scope to only Bills")
    assert "version 2" in reply.text
    text = _doc(tmp_path, "shop-test-plan-v2.docx")
    assert "First draft" in text and "Updated: in scope" in text and "2.0" in text
    assert "in_scope: Bills, Visitors" not in _notes(tmp_path)
    assert "Bills, Visitors" in _doc(tmp_path)  # version 1 is untouched
    nothing = _say(chat, session, "change the scope to something else entirely")
    assert "did not catch" in nothing.text


def test_what_he_said_is_checked_against_the_records(tmp_path: Path) -> None:
    chat = _chat(
        tmp_path, FakeLLM(["Good.\nNOTE: result | All of Bills passed", NOTHING, NOTHING, WORDING])
    )
    p = ProjectStore(tmp_path).open("shop")
    store = CaseStore(p.db)
    case = store.add(
        title="Bill total", area="Bills", priority=Priority.HIGH, steps=["x"], expected="y"
    )
    store.add_run(batch="b1", case_id=case.id, task_id="t1", status=RunStatus.FAILED, actual="z",
                  evidence_ids=[])  # fmt: skip
    FindingStore(p.db).add(
        task_id="t1", title="Total is wrong", severity=Severity.HIGH, description="", expected="",
        actual="", url="", evidence_ids=[],
    )  # fmt: skip
    p.close()
    session = chat.start("shop")
    _say(chat, session, "all of bills passed yesterday")
    asked = _say(chat, session, "write the test plan")
    assert f"{case.id} did not pass" in asked.text
    _say(chat, session, "just write it")
    text = _doc(tmp_path)
    assert "0 passed, 1 failed, 0 blocked" in text and "Total is wrong" in text
    assert "All of Bills passed" not in text


def test_another_request_is_not_taken_as_the_answer(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM(["Sure."]))
    session = chat.start("shop")
    _say(chat, session, "write the test plan")
    assert _say(chat, session, "what does exit criteria mean?").text == "Sure."
    chat2 = _say(chat, session, "write the test plan")
    assert "senior" in chat2.text
    assert "not writing it" in _say(chat, session, "never mind").text


def test_the_model_being_down_loses_nothing(tmp_path: Path) -> None:
    class _Down(FakeLLM):
        def complete(self, messages: Any, tools: Any) -> Any:
            raise ProviderError("no answer")

    chat = _chat(tmp_path, _Down([]))
    reply = _say(chat, chat.start("shop"), "write the test plan, Meera approves")
    assert reply.kind == "error" and "no answer" in reply.text


def test_an_unreadable_reading_is_said_and_tried_again(tmp_path: Path) -> None:
    found = json.dumps({"notes": [{"from": 1, "topic": "approver", "text": "Meera"}]})
    chat = _chat(tmp_path, FakeLLM(["hm", "hm", WORDING, found]))
    session = chat.start("shop")
    reply = _say(chat, session, "write the test plan without questions, Meera approves")
    assert "version 1" in reply.text and "may have missed" in reply.text
    docs: Any = chat._documents  # pyright: ignore[reportPrivateUsage]
    notes, all_read = docs.catch_up("shop", RecordingProgressSink())
    assert all_read and [n.text for n in notes] == ["Meera"]


def test_web_research_is_a_reference_and_never_a_fact(tmp_path: Path) -> None:
    page = "https://method.example/billing"
    asked: list[str] = []

    def search(question: str) -> str:
        asked.append(question)
        return f"Rounding is a common risk. Use 3 currencies.\nSOURCE: {page}"

    words = json.dumps(
        {"purpose": [], "risks": [], "approach": [
            {"text": "Rounding of amounts is tested.", "from": ["W"]},
            {"text": "Use 3 currencies.", "from": ["W"]},
        ]}
    )  # fmt: skip
    llm = FakeLLM([NOTED, NOTHING, words])
    chat = _chat(tmp_path, llm, ResearchService(tmp_path, search=search))
    session = chat.start("shop")
    _say(chat, session, RELEASE)
    reply = _say(chat, session, "just write the test plan")
    text = _doc(tmp_path)
    assert page in text and page in reply.text and "Rounding of amounts is tested." in text
    assert "3 currencies" not in text
    assert len(asked) == 1 and "shop.test" not in asked[0]


@pytest.mark.parametrize(
    ("note", "said", "before", "ok"),
    [
        ("Release on Friday", "release is on friday", "", True),
        ("Bills", "only bils changed", "", True),
        ("Mobile app", "no, only web", "Is the mobile app in this release too?", True),
        ("Release on 26 December", "release is on friday", "", False),
        ("Load testing with 100 users", "yes", "Shall I add load testing with 100 users?", True),
        ("Load testing", "the bills page looks odd to me today, no idea why", "Load testing?",
         False),
        ("Chrome and Firefox", "it should look good", "", False),
    ],
)  # fmt: skip
def test_a_note_must_be_in_his_words(note: str, said: str, before: str, ok: bool) -> None:
    assert carried_by(note, said, before) is ok


def test_a_sentence_must_rest_on_what_it_names() -> None:
    known = "in scope: Bills. approves: Meera"
    assert rests_on("Bills is tested first.", "in scope: Bills", known, method=False)
    assert not rests_on("Raj signs. Then Raj leaves Pune.", known, known, method=True)
    assert not rests_on("The weather is nice.", "in scope: Bills", known, method=False)


@pytest.mark.parametrize(
    ("text", "command"),
    [
        ("write the test plan", "/testplan"),
        ("can you make me a professional test plan in word?", "/testplan"),
        ("create a test plan for bills, Meera approves", "/testplan"),
        ("i want a test plan", "/testplan"),
        ("write a Test plan for the site", "/testplan"),
        ("i want you create a test Plan document", "/testplan"),
        ("i want you to write a test plan", "/testplan"),
        ("i need to write a test plan", "/testplan"),
        ("Test Plan", "/testplan"),
        ("test plan for the site", "/testplan"),
        ("test plan for bills is wrong", ""),
        ("where is the test plan?", ""),
        ("run the test plan", ""),
        ("just write it", "/testplan now"),
        ("write the test plan without asking", "/testplan now"),
        ("what is a test plan?", ""),
        ("test plan is what exactly", ""),
        ("open the test plan page", ""),
        ("create a test plan page case", ""),
        ("write the test plan and then run all cases", ""),
        ("write test cases for Bills", ""),
    ],
)
def test_words_for_the_test_plan(text: str, command: str) -> None:
    assert plan_command(text) == command


def test_a_note_line_is_never_streamed() -> None:
    shown: list[str] = []
    stream = AnswerStream(shown.append)
    for i in range(0, len(NOTED), 5):
        stream.feed(NOTED[i : i + 5])
    stream.finish()
    assert "".join(shown).strip() == NOTED.split("\n", 1)[0]


def test_notes_come_with_picks_and_with_jobs_and_copied_lines_go() -> None:
    talk = parse_intent("Noted: risk: made up\nWhich?\nNOTE: risk | Payments\nPICK: a | b")
    assert talk.text == "Which?" and [o.label for o in talk.options] == ["a", "b"]
    assert [d.text for d in talk.notes] == ["Payments"]
    job = parse_intent('{"type": "qa", "area": "Bills"}\nNOTE: in_scope | Bills')
    assert job.type == "qa" and len(job.notes) == 1
    assert parse_intent("NOTE: remember to breathe").text == "NOTE: remember to breathe"


def test_long_talk_is_read_in_pieces_once(tmp_path: Path) -> None:
    llm = FakeLLM([NOTHING] * 9)
    chat = _chat(tmp_path, llm)
    p = ProjectStore(tmp_path).open("shop")
    for i in range(40):
        CaseStore(p.db).add_message("s", "user", f"{i} " + "word " * 200)
    p.close()
    docs: Any = chat._documents  # pyright: ignore[reportPrivateUsage]
    docs.catch_up("shop", RecordingProgressSink())
    calls = len(llm.requests)
    sent = " ".join(str(m.content) for r in llm.requests for m in r)
    assert 3 <= calls <= 5 and all(f". Tester: {i} word" in sent for i in range(40))
    docs.catch_up("shop", RecordingProgressSink())
    assert len(llm.requests) == calls


def test_service_works_without_the_chat(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM([WORDING])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    qa: QAService = chat._qa  # pyright: ignore[reportPrivateUsage]
    docs = DocumentService(tmp_path, llm=lambda _s: llm, qa=qa)
    got = docs.write_test_plan("shop", RecordingProgressSink(), CancellationToken())
    names: Sequence[str] = got.to_confirm
    assert Path(got.path).exists() and "who approves this plan" in names
    assert docs.plan_exists("shop") and NoteState.ACTIVE and Topic.RISK


@pytest.mark.parametrize(
    "text",
    ["write a Test plan for the site", "Test plan for the site", "wirte a test paln for the site"],
)
def test_a_test_plan_for_the_site_is_the_document(tmp_path: Path, text: str) -> None:
    """Never the planning of scenarios and cases: that is another job."""
    chat = _chat(tmp_path, FakeLLM([]))
    session = chat.start("shop")
    assert chat._document_said(session, text) == "/testplan"  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    ("text", "before", "tells"),
    [
        ("the release is on Friday", "", True),
        ("we care most about payments", "", True),
        ("run it on Chrome only", "", True),
        ("Meera", "Who approves this plan?", True),
        ("run by me and Asha", "Who does the testing?", True),
        ("i want you create a test Plan document", "", False),
        ("write a Test plan for the site", "", False),
        ("create a test plan for bills, Meera approves", "", True),
        ("3", "What should we look at?", False),
        ("/open web", "", False),
        ("open the bills page", "", False),
        ("what bugs did you find?", "", False),
        ("what does exit criteria mean?", "Who approves this plan?", False),
        ("https://shop.test/login", "", False),
    ],
)
def test_only_messages_that_may_tell_a_fact_are_read(text: str, before: str, tells: bool) -> None:
    assert tells_something(text, before) is tells


def test_a_chat_full_of_orders_needs_no_model_to_ask_its_questions(tmp_path: Path) -> None:
    llm = FakeLLM([])
    chat = _chat(tmp_path, llm)
    p = ProjectStore(tmp_path).open("shop")
    for _ in range(60):
        CaseStore(p.db).add_message("s", "user", "open the bills page")
        CaseStore(p.db).add_message("s", "sentinel", "done " * 300)
    p.close()
    asked = _say(chat, chat.start("shop"), "i want you create a test Plan document")
    assert "Who approves this plan?" in asked.text and llm.requests == []


def test_the_fast_model_reads_and_the_strong_one_writes(tmp_path: Path) -> None:
    _shop(tmp_path)
    fast, strong = FakeLLM([NOTHING]), FakeLLM([WORDING])
    chat = _build(tmp_path, fast, MemoryKeyStore(), [])
    docs = DocumentService(
        tmp_path, llm=lambda _s: strong, reader=lambda _s: fast,
        qa=chat._qa,  # pyright: ignore[reportPrivateUsage]
    )  # fmt: skip
    p = ProjectStore(tmp_path).open("shop")
    CaseStore(p.db).add_message("s", "user", "we care most about payments")
    p.close()
    sink = RecordingProgressSink()
    docs.catch_up("shop", sink)
    docs.write_test_plan("shop", sink, CancellationToken())
    assert len(fast.requests) == 1 and len(strong.requests) == 1
    steps = [e.message for e in sink.events if e.kind == "document.step"]
    assert steps[0].startswith("Reading 1 message of yours") and "longest step" in steps[1]


def test_a_long_wait_says_how_long(tmp_path: Path) -> None:
    sink = RecordingProgressSink()
    with still_waiting(sink, every=0.01):
        time.sleep(0.05)
    seen = len(sink.events)
    assert seen >= 1 and sink.events[0].kind == "document.wait"
    time.sleep(0.03)
    assert len(sink.events) == seen  # nothing after the answer
