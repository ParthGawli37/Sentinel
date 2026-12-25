"""ADR-038: Sentinel's own quality picture and its reasoned suggestions."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sentinel.history.cases import CaseStatus, CaseStore, Priority, RunStatus
from sentinel.history.store import HistoryStore, TaskStatus
from sentinel.llm import FakeLLM
from sentinel.policy import EnvClass
from sentinel.ports import RecordingProgressSink
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.services.brain import Rank, picture
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.knowledge import KnowledgeStore, NavItem, Workflow
from sentinel.workspace.locators import LocatorStore
from sentinel.workspace.profiles import Project, ProjectProfile, ProjectStore, Target
from tests.headless.test_roles_and_guide import SITE, _build, _Yes


def _project(home: Path) -> Project:
    store = ProjectStore(home)
    store.create(
        ProjectProfile(
            name="shop",
            targets=[Target(name="d", url=SITE + "/", env=EnvClass.STAGING, kind_confirmed=True)],
        )
    )
    return store.open("shop")


def _case(cases: CaseStore, title: str, area: str, status: CaseStatus = CaseStatus.APPROVED):
    return cases.add(
        title=title, area=area, priority=Priority.HIGH, steps=["s"], expected="e", status=status
    )


def test_empty_project_suggests_the_first_steps(tmp_path: Path) -> None:
    pic = picture(_project(tmp_path), has_login=False)
    assert [s.command for s in pic.suggestions] == ["/login", "/investigate"]
    assert pic.suggestions[0].rank is Rank.SETUP
    assert "behind the login" in pic.suggestions[0].why
    assert pic.since_lines() == []


def test_broken_comes_first_and_every_pick_says_why(tmp_path: Path) -> None:
    p = _project(tmp_path)
    history = HistoryStore(p.db, p.log_dir)
    history.create_task("task_1", "Investigate whether this site works: look only")
    history.update("task_1", status=TaskStatus.DONE, summary="Works with problems.")
    cases = CaseStore(p.db)
    cart = _case(cases, "Cart total", "Cart")
    login = _case(cases, "Login works", "Login")
    never = _case(cases, "Search finds items", "Search")
    _case(cases, "Draft one", "Search", CaseStatus.DRAFT)
    cases.add_run(batch="b1", case_id=cart.id, task_id="task_1", status=RunStatus.PASSED,
                  actual="ok", evidence_ids=[])  # fmt: skip
    cases.add_run(batch="b2", case_id=cart.id, task_id="task_1", status=RunStatus.FAILED,
                  actual="total shows 0", evidence_ids=[])  # fmt: skip
    for status in (RunStatus.PASSED, RunStatus.FAILED, RunStatus.PASSED):
        cases.add_run(batch="b", case_id=login.id, task_id="task_1", status=status,
                      actual="", evidence_ids=[])  # fmt: skip
    findings = FindingStore(p.db)
    same = {"description": "d", "expected": "e", "actual": "a", "url": SITE, "evidence_ids": []}
    low = findings.add(task_id="task_1", title="Typo on footer", severity=Severity.LOW, **same)
    high = findings.add(
        task_id="task_1", title="Checkout returns 500", severity=Severity.HIGH, **same
    )
    knowledge = KnowledgeStore(p.db)
    knowledge.save_workflow(Workflow(module="Bills"))
    knowledge.save_navigation([NavItem(label="Bills"), NavItem(label="Complaints")])
    LocatorStore(p.db).seen("/cart", [("Pay", {"text": "Pay"})], "task_1")
    LocatorStore(p.db).healed("/cart", "Pay", "found by its text")

    pic = picture(p, ["Tenant"], has_login=True)
    commands = [s.command for s in pic.suggestions]
    assert commands[:3] == [f"/runcases {cart.id}", f"/recheck {high.code}", f"/recheck {low.code}"]
    assert pic.suggestions[1].rank is Rank.BROKEN and pic.suggestions[2].rank is Rank.NOT_RECHECKED
    assert "total shows 0" in pic.suggestions[0].why
    assert commands[3] == f"/runcases {login.id}" and "flaky" in pic.suggestions[3].why
    assert "/investigate Tenant" in commands and f"/runcases {never.id}" in commands
    assert "/runall" in commands and "/qa Bills" in commands and "/explore" in commands
    assert commands[-1] == "/investigate" and "changed" in pic.suggestions[-1].why
    assert all(s.why for s in pic.suggestions)
    ranks = [s.rank for s in pic.suggestions]
    assert ranks == sorted(ranks)
    since = pic.since_lines()
    assert since[0].startswith("Last run just now finished: Works with problems.")
    assert since[1] == (
        "Open: 2 findings not re-checked, 1 case failing, 1 case flaky, 1 role never checked."
    )
    assert since[2].startswith("Changed: 1 element(s) on /cart")


def test_an_old_check_is_stale(tmp_path: Path) -> None:
    p = _project(tmp_path)
    history = HistoryStore(p.db, p.log_dir)
    history.create_task("task_1", "Investigate whether this site works: look only")
    later = datetime.now(UTC) + timedelta(days=5)
    pic = picture(p, has_login=True, now=later)
    assert pic.suggestions[-1].rank is Rank.STALE and "5 days ago" in pic.suggestions[-1].why


def test_the_chat_opens_with_since_last_time(tmp_path: Path) -> None:
    p = _project(tmp_path)
    history = HistoryStore(p.db, p.log_dir)
    history.create_task("task_1", "Check the cart")
    history.update("task_1", status=TaskStatus.FAILED, summary="Cart did not load.")
    found = FindingStore(p.db).add(
        task_id="task_1", title="Cart returns 500", severity=Severity.HIGH, description="d",
        expected="e", actual="a", url=SITE, evidence_ids=[],
    )  # fmt: skip
    llm = FakeLLM(
        ['{"type": "answer", "text": "A cart.", "options": [{"label": "Write cases", '
         '"command": "/qa cart", "recommended": true}]}']
    )  # fmt: skip
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("shop")
    hello = chat.welcome(session)
    assert "Since last time:\n- Last run just now failed: Cart did not load." in hello.text
    assert hello.options == [] and hello.next_command == f"/recheck {found.code}"
    assert f"Shall I check {found.code} again? Cart returns 500." in hello.text
    reply = chat.turn(
        session, "tell me about the cart", approvals=_Yes(), sink=RecordingProgressSink()
    )
    assert reply.options == []  # an answer is only an answer (ADR-041)
    assert "Quality picture" in str(llm.requests[0][0].content)
    assert "Cart returns 500" in str(llm.requests[0][0].content)


def test_it_knows_its_surroundings_and_says_what_it_cannot_do(tmp_path: Path) -> None:
    from sentinel.services.words import plain_command

    _project(tmp_path)
    assert plain_command("what can you control?") == "/around"
    assert plain_command("where are we") == "/around"
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    session = chat.start("shop")
    reply = chat.turn(session, "what can you control right now?", approvals=_Yes(),
                      sink=RecordingProgressSink())  # fmt: skip
    assert reply.text.startswith("What I can reach right now:")
    assert f"Project shop: {SITE}/ (test site)" in reply.text
    assert "Web browser: open, click, type" in reply.text
    assert "No test login saved" in reply.text and "Other programs on this PC" in reply.text
    assert "Android: ADB is not set up" in reply.text or "Android:" in reply.text
    nowhere = chat.start("")
    assert "No project open" in chat.turn(nowhere, "/around", approvals=_Yes(),
                                          sink=RecordingProgressSink()).text  # fmt: skip
    assert "Your surroundings" in chat.context("shop")
