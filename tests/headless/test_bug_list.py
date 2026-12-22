"""ADR-044: a bug list a person can read, and "verify them" that checks every bug."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from sentinel.llm import FakeLLM
from sentinel.llm.router import Router
from sentinel.llm.types import ToolCall
from sentinel.policy import EnvClass
from sentinel.ports import RecordingProgressSink
from sentinel.ports.contracts import ApprovalDecision, ApprovalRequest
from sentinel.reporting.findings import Finding, FindingStore, Severity, Verification
from sentinel.services.chat import ChatOption, ChatReply, ChatService
from sentinel.services.words import plain_command
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectProfile, ProjectStore, Target
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import SITE, _build, call

Reply = str | ToolCall | list[ToolCall]


class _Yes:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append(request.action)
        return ApprovalDecision.ALLOW


def _add(
    store: FindingStore,
    title: str,
    *,
    severity: Severity = Severity.HIGH,
    actual: str = "",
    url: str = SITE + "/bills",
    task: str = "task_1",
) -> Finding:
    return store.add(
        task_id=task, title=title, severity=severity, description="d", expected="e",
        actual=actual, url=url, evidence_ids=[],
    )  # fmt: skip


@pytest.fixture
def store(tmp_path: Path) -> FindingStore:
    _shop(tmp_path)
    return FindingStore(ProjectStore(tmp_path).open("shop").db)


def _say(chat: ChatService, text: str, yes: _Yes | None = None) -> ChatReply:
    return chat.turn(
        chat.start("shop"), text, approvals=yes or _Yes(), sink=RecordingProgressSink()
    )


# -- codes -------------------------------------------------------------------------
def test_bugs_get_short_codes_that_can_be_typed_loosely(store: FindingStore) -> None:
    first, second = _add(store, "Total is wrong"), _add(store, "Save does nothing")
    assert (first.code, second.code) == ("BUG-01", "BUG-02")
    for typed in ("BUG-02", "bug-2", "bug 2", second.id):
        assert store.get(typed).id == second.id


def test_old_bugs_without_a_code_get_one_in_the_order_found(tmp_path: Path) -> None:
    _shop(tmp_path)
    db = ProjectStore(tmp_path).open("shop").db
    for i, title in enumerate(["Total is wrong", "Save does nothing", "Total wrong"]):
        db.execute(
            "INSERT INTO findings (id, task_id, title, severity, description, expected, actual,"
            " url, evidence_ids, status, created_at)"
            " VALUES (?, 't', ?, 'high', '', '', '', ?, '[]', 'unverified', ?)",
            (f"fd_{i}", title, SITE + "/bills", f"2026-12-0{i + 1}"),
        )
    bugs = FindingStore(db).bugs()
    assert [(b.code, b.title, b.seen) for b in bugs] == [
        ("BUG-01", "Total is wrong", 2), ("BUG-02", "Save does nothing", 1),
    ]  # fmt: skip


# -- the same bug twice ------------------------------------------------------------
@pytest.mark.parametrize(
    ("one", "two", "same"),
    [
        ("No validation errors shown on empty login form",
         "Validation errors are missing on the empty login form", True),
        ("Society selector does not open", "The society selector doesn't open on click", True),
        ("Email field accepts blank values", "Phone field accepts blank values", False),
        ("Validation error shown on login form", "No validation error on login form", False),
        ("Page returns 404", "Page returns 500", False),
    ],
)  # fmt: skip
def test_the_same_bug_on_the_same_page_is_kept_as_one(
    store: FindingStore, one: str, two: str, same: bool
) -> None:
    _add(store, one)
    _add(store, two)
    assert len(store.bugs()) == (1 if same else 2)
    assert len(store.list()) == 2  # nothing is thrown away


def test_the_same_words_on_another_page_are_another_bug(store: FindingStore) -> None:
    _add(store, "Save does nothing", url=SITE + "/bills?id=1")
    _add(store, "Save does nothing", url=SITE + "/bills?id=2")
    _add(store, "Save does nothing", url=SITE + "/notices")
    assert [b.seen for b in store.bugs()] == [2, 1]


def test_a_person_can_say_two_bugs_are_the_same(tmp_path: Path, store: FindingStore) -> None:
    _add(store, "Total is wrong")
    _add(store, "Sum of the bill is off")
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    said = _say(chat, "BUG-02 is the same as BUG-01")
    assert "BUG-01" in said.text
    assert [(b.code, b.seen) for b in store.bugs()] == [("BUG-01", 2)]
    assert store.get("BUG-02").code == "BUG-01"  # the old code still finds it
    assert _add(store, "Logo is missing").code == "BUG-03"  # and is never used again


def test_a_status_is_for_the_bug_not_for_one_sighting(store: FindingStore) -> None:
    _add(store, "Total is wrong")
    again = _add(store, "Total wrong")
    store.set_status(again.id, Verification.REJECTED, "by design")
    assert [b.status for b in store.bugs()] == [Verification.REJECTED]


# -- severity ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("title", "given", "kept"),
    [
        ("Typo in the page heading", Severity.HIGH, Severity.LOW),
        ("Icons overlap the label", Severity.MEDIUM, Severity.LOW),
        ("Save crashes and the label overlaps", Severity.HIGH, Severity.HIGH),
        ("Bills page answers HTTP 500", Severity.LOW, Severity.MEDIUM),
        ("Total is wrong", Severity.HIGH, Severity.HIGH),
    ],
)
def test_looks_are_low_and_crashes_are_not(
    store: FindingStore, title: str, given: Severity, kept: Severity
) -> None:
    assert _add(store, title, severity=given).severity is kept


def test_a_person_can_set_the_severity(tmp_path: Path, store: FindingStore) -> None:
    _add(store, "Total is wrong")
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    assert "low" in _say(chat, "BUG-01 is low").text.lower()
    assert store.bugs()[0].severity is Severity.LOW


# -- the list ----------------------------------------------------------------------
def test_the_list_is_worst_first_whole_and_without_long_ids(
    tmp_path: Path, store: FindingStore
) -> None:
    _add(store, "Typo in the heading")
    for i in range(18):
        _add(store, f"Total is wrong for case{i} number", severity=Severity.MEDIUM)
    _add(store, "Nobody can log in", severity=Severity.CRITICAL)
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    text = _say(chat, "what bugs did you find?").text
    assert text.startswith("20 open bugs, worst first")
    assert text.count("BUG-") == 20 and "fd_" not in text
    assert text.index("Nobody can log in") < text.index("case3") < text.index("Typo")


@pytest.mark.parametrize(
    "text",
    ["fix bugs that needs fixing list them in priority to severity levels up Low , Medium , High",
     "fix the bugs", "can you fix BUG-01"],
)  # fmt: skip
def test_fix_the_bugs_says_plainly_what_sentinel_can_do(
    tmp_path: Path, store: FindingStore, text: str
) -> None:
    _add(store, "Total is wrong")
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])  # no model needed
    reply = _say(chat, text)
    assert "can't change the app's code" in reply.text and "BUG-01" in reply.text
    assert [o.command for o in reply.options] == ["/recheck all", "/export excel"]


@pytest.mark.parametrize(
    ("text", "command"),
    [
        ("verify them are they bug", "/recheck all"),
        ("verify them", "/recheck all"),
        ("check if they are real bugs", "/recheck all"),
        ("re-check all the bugs", "/recheck all"),
        ("verify BUG-03", "/recheck BUG-03"),
        ("check bug 3 again", "/recheck BUG-03"),
        ("BUG-03 is real", "/verify BUG-03"),
        ("bug 3 is not a bug", "/reject BUG-03"),
        ("is the login fixed?", ""),
        ("how do I fix flaky tests", ""),
    ],
)
def test_plain_words_for_bugs(text: str, command: str) -> None:
    assert plain_command(text) == command


# -- verify them all ---------------------------------------------------------------
def _found(*bugs: tuple[str, str, str]) -> list[Reply]:
    """One run per bug: (path, title, actual)."""
    out: list[Reply] = []
    for path, title, actual in bugs:
        out += [
            "plan",
            call("browser_open", url=SITE + path),
            call("record_finding", title=title, severity="high", description="open the page",
                 expected="works", actual=actual, evidence_ids=[]),
            call("finish", summary="found one", passed=False),
        ]  # fmt: skip
    return out


def test_verify_them_checks_every_bug_after_one_yes(tmp_path: Path) -> None:
    _shop(tmp_path)
    seen: list[str] = []
    llm = FakeLLM(
        [
            *_found(
                ("/", "Home title is wrong", "Home"),
                ("/orders", "Filter keeps old rows", "the list still shows rows from before"),
                ("/bills", "Total is not updated", "the total stays the same after paying"),
            ),
            # BUG-02 and BUG-03 cannot be settled from the recording: the page is looked at.
            "plan", call("browser_open", url=SITE + "/orders"),
            call("finish", summary="The old rows are still there.", passed=False),
            "plan", call("browser_open", url=SITE + "/bills"),
            call("finish", summary="The total changed at once.", passed=True),
            "Two of them deserve a second look.",
        ]
    )  # fmt: skip
    chat = _build(tmp_path, llm, MemoryKeyStore(), seen)
    for path in ("/", "/orders", "/bills"):
        chat._tasks.run("shop", f"check {path}", approvals=_Yes(), sink=RecordingProgressSink())  # type: ignore[attr-defined]
    yes = _Yes()
    reply = _say(chat, "verify them are they bug", yes)
    assert len(yes.asked) == 1
    lines = {b: next(ln for ln in reply.text.splitlines() if b in ln)
             for b in ("BUG-01", "BUG-02", "BUG-03")}  # fmt: skip
    assert "real" in lines["BUG-01"]
    assert "still there" in lines["BUG-02"] and "BUG-02 is real" in reply.text
    assert "not see" in lines["BUG-03"]
    bugs = FindingStore(ProjectStore(tmp_path).open("shop").db).bugs()
    # Only the recording itself (no model) may confirm a bug; a look leaves it to the person.
    assert [b.status for b in bugs] == [
        Verification.VERIFIED, Verification.UNVERIFIED, Verification.UNVERIFIED,
    ]  # fmt: skip
    assert "unverified" not in reply.text


def test_no_means_nothing_is_checked(tmp_path: Path, store: FindingStore) -> None:
    class No:
        def request(self, request: ApprovalRequest) -> ApprovalDecision:
            return ApprovalDecision.DENY

    _add(store, "Total is wrong")
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    reply = chat.turn(
        chat.start("shop"), "verify them", approvals=No(), sink=RecordingProgressSink()
    )
    assert reply.text.startswith("OK")


# -- agreements --------------------------------------------------------------------
def test_what_is_agreed_in_chat_sticks(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(["I can write them as BUG-01: short title.", "Done.", "Hello."])
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("shop")
    for text in ("give bugs a small code", "yes from now on use this pattern"):
        chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())
    later = _build(tmp_path, llm, MemoryKeyStore(), [])
    _say(later, "hi")  # another chat, another day
    prompt = str(llm.requests[-1][0].content)
    assert "yes from now on use this pattern" in prompt and "BUG-01: short title" in prompt
    assert "from now on use this pattern" in _say(later, "what did we agree?").text
    _say(later, "forget what we agreed")
    assert "Nothing" in _say(later, "what did we agree?").text


def test_the_prompt_never_shows_the_long_id(tmp_path: Path, store: FindingStore) -> None:
    f = _add(store, "Total is wrong")
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    prompt = chat.context("shop")
    assert "BUG-01" in prompt and f.id not in prompt
    assert json.dumps(f.id) not in prompt


def test_the_sentence_after_a_run_is_not_also_written_live(tmp_path: Path) -> None:
    """The answer once came twice: written live, then printed again with the result."""
    _shop(tmp_path)
    llm = FakeLLM(_found(("/", "Home title is wrong", "Home")))
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    chat._tasks.run("shop", "check", approvals=_Yes(), sink=RecordingProgressSink())  # type: ignore[attr-defined]
    chat._llm = lambda _sink: Router([("m", FakeLLM(["The title is worth a look."]))])  # type: ignore[attr-defined]
    sink = RecordingProgressSink()
    reply = chat.turn(chat.start("shop"), "check BUG-01 again", approvals=_Yes(), sink=sink)
    assert reply.text.count("worth a look") == 1 and reply.streamed == ""
    assert not [e for e in sink.events if e.kind == "chat.delta"]


def test_a_run_knows_the_bugs_already_in_the_list(tmp_path: Path) -> None:
    _shop(tmp_path)
    llm = FakeLLM(
        [
            *_found(("/", "Total is wrong", "x")),
            "plan",
            call("browser_open", url=SITE + "/"),
            call("record_finding", title="Sum of the bill is off", severity="medium",
                 description="d", expected="e", actual="a", evidence_ids=[], same_as="BUG-01"),
            call("record_finding", title="Logo is missing", severity="low",
                 description="d", expected="e", actual="a", evidence_ids=[], same_as="BUG-77"),
            call("finish", summary="done", passed=False),
        ]
    )  # fmt: skip
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    for _ in range(2):
        chat._tasks.run("shop", "check", approvals=_Yes(), sink=RecordingProgressSink())  # type: ignore[attr-defined]
    assert "BUG-01 Total is wrong" in str(llm.requests[-1][0].content)
    bugs = FindingStore(ProjectStore(tmp_path).open("shop").db).bugs()
    assert [(b.title, b.seen) for b in bugs] == [("Total is wrong", 2), ("Logo is missing", 1)]


def test_fix_the_bugs_typed_with_a_number_still_gets_the_plain_answer(
    tmp_path: Path, store: FindingStore
) -> None:
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    option = ChatOption(label="Show findings", command="/findings")
    steps = chat.plan_pick([option], "fix bugs that needs fixing list them in priority")
    assert [s.text for s in steps] == ["/fix"]


def test_a_live_site_is_only_looked_at(tmp_path: Path) -> None:
    ProjectStore(tmp_path).create(
        ProjectProfile(
            name="shop", targets=[Target(name="d", url=SITE + "/", env=EnvClass.PRODUCTION)]
        )
    )
    store = FindingStore(ProjectStore(tmp_path).open("shop").db)
    _add(store, "Total is wrong")
    llm = FakeLLM(
        ["plan", call("finish", summary="Could not check: no login.", passed=False), "Ok."]
    )
    reply = _say(_build(tmp_path, llm, MemoryKeyStore(), []), "check BUG-01 again")
    assert "I could not check it" in reply.text
    assert store.bugs()[0].status is Verification.UNVERIFIED


def test_joining_a_confirmed_bug_keeps_it_confirmed(store: FindingStore) -> None:
    _add(store, "Total is wrong")
    store.set_status(_add(store, "Sum of the bill is off").id, Verification.VERIFIED)
    assert store.merge("BUG-02", into="BUG-01").status is Verification.VERIFIED


def test_bugs_can_be_written_up_without_any_test_case(tmp_path: Path, store: FindingStore) -> None:
    _add(store, "Total is wrong")
    _add(store, "Total wrong")
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    _say(chat, "/export excel")
    [path] = [p for p in tmp_path.rglob("*.xlsx") if "templates" not in p.parts]
    sheet = load_workbook(path)["Defects"]
    assert [sheet[f"A{r}"].value for r in (5, 6)] == ["BUG-01", None]
