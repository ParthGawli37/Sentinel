"""28 Dec, second chat: a hands-off run went on by itself after start-up. What was typed did
not reach it, Ctrl+C gave the prompt back while it still ran, and the last request was lost."""

from __future__ import annotations

from pathlib import Path

import pytest

import sentinel.interfaces.cli.app as cli
from sentinel.history.auto import AutoJobStore, JobStatus
from sentinel.history.cases import CaseStore, Priority, RunStatus
from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.ports import RecordingProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.chat import ChatService
from sentinel.services.steer import other_work, set_aside
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import SITE, _build
from tests.headless.test_steering import READY, _Person

ASIDE = (
    "i have ask review from developer cause the societies onboarding error is only on staging "
    "site not the live main site , so pay littleon that, for not check the credit notes"
)
WORDS = "when you fetch report switch the societies from the top bar"
DONE = call("finish", summary="Fine.", passed=True)


def _cut_off_job(home: Path, said: str = "") -> None:
    project = ProjectStore(home).open("shop")
    try:
        store = AutoJobStore(project.db)
        job = store.create(["fetch report", "switch societies"], said=said)
        job.status, job.pid = JobStatus.STOPPED, 0
        store.save(job)
    finally:
        project.close()


def _said(home: Path, *messages: tuple[str, str]) -> None:
    project = ProjectStore(home).open("shop")
    try:
        for role, text in messages:
            CaseStore(project.db).add_message("chat_1", role, text)
    finally:
        project.close()


def _chat(home: Path, llm: FakeLLM) -> ChatService:
    return _build(home, llm, MemoryKeyStore(), [])


def test_a_cut_off_run_goes_on_inside_the_chat(tmp_path: Path) -> None:
    _shop(tmp_path)
    _said(tmp_path, ("user", WORDS), ("sentinel", "Working on it."))
    _cut_off_job(tmp_path, WORDS)
    token = CancellationToken()
    seen: list[str] = []

    class Llm(FakeLLM):
        def complete(self, messages, tools):  # type: ignore[no-untyped-def]
            seen.append("\n".join(m.content for m in messages))
            if len(seen) == 2:
                chat.overhear(session, "pick Green Park first", token)
            if len(seen) == 4:
                chat.overhear(session, "stop", token)
            return super().complete(messages, tools)

    look = call("browser_open", url=f"{SITE}/orders")
    chat = _chat(tmp_path, Llm(["plan", look, look, look, look, DONE]))
    session = chat.reopen("shop")
    assert "stopped" in chat.welcome(session).text
    person = _Person()
    reply = chat.turn(
        session, "continue", approvals=person, sink=RecordingProgressSink(), cancel=token
    )
    assert seen, reply.text
    assert not person.asked  # it was agreed to before
    assert WORDS in seen[0] and "one part of a bigger job" in seen[0]
    assert "The person says: pick Green Park first" in seen[2]
    assert token.cancelled and session.work is not None, reply.text


def test_something_else_typed_during_a_run_is_done_next(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat, token = _chat(tmp_path, FakeLLM([])), CancellationToken()
    session = chat.reopen("shop")
    assert "do that next" in chat.overhear(session, READY, token)
    assert token.cancelled and token.instead == READY.strip()


def test_the_last_request_is_not_lost_when_the_window_closes(tmp_path: Path) -> None:
    _shop(tmp_path)
    _said(tmp_path, ("sentinel", "What next?"), ("user", READY))
    _cut_off_job(tmp_path, WORDS)
    chat = _chat(tmp_path, FakeLLM([]))
    session = chat.reopen("shop")
    hello = chat.welcome(session)
    assert hello.offer is not None and hello.offer.label == "Do what you asked for last"
    assert hello.view is not None and any(f.name == "Stopped" for f in hello.view.facts)
    said = chat.meant(session, "yes")
    plan = chat.turn(session, said, approvals=_Person(), sink=RecordingProgressSink())
    assert "4. Check that this is true: New tab in Bank" in plan.text


def test_what_was_set_aside_is_not_suggested(tmp_path: Path) -> None:
    aside = set_aside([ASIDE])
    assert aside("Onboard society with duplicate code") and not aside("Fetch report by vendor")
    assert not aside("Credit note total is wrong")
    again = set_aside([ASIDE, "now test the society onboarding again"])
    assert not again("Onboard society with duplicate code")
    assert set_aside(["ignore the login bugs"])("Login fails twice")

    _shop(tmp_path)
    project = ProjectStore(tmp_path).open("shop")
    try:
        store = CaseStore(project.db)
        for title in ("Onboard society with duplicate code", "Pay a bill twice"):
            case = store.add(
                title=title, area="x", steps=["a"], expected="b", priority=Priority.HIGH
            )
            store.add_run(
                batch="b1", case_id=case.id, task_id="", status=RunStatus.FAILED,
                actual="no", evidence_ids=[],
            )  # fmt: skip
    finally:
        project.close()
    _said(tmp_path, ("user", ASIDE), ("sentinel", "Understood."))
    labels = [o.about for o in _chat(tmp_path, FakeLLM([])).next_steps("shop")]
    assert any("Pay a bill" in x for x in labels) and not any("Onboard" in x for x in labels)


@pytest.mark.parametrize(
    ("text", "other"),
    [
        ("stop this and check the Taxes page", "check the Taxes page"),
        ("no, leave it, open Bills", "open Bills"),
        ("this is not what I asked", "this is not what I asked"),
        ("use the QA society instead", ""),
        ("stop scrolling, click Fetch", ""),
        ("skip that step", ""),
        ("leave that field empty", ""),
        ("no, pick Green Park", ""),
    ],
)
def test_other_work(text: str, other: str) -> None:
    assert other_work(text) == other


def test_ctrl_c_waits_for_the_step_and_does_not_leave_the_run_behind() -> None:
    import _thread
    import time

    ended: list[str] = []

    def work(cancel: CancellationToken) -> str:
        time.sleep(0.25)
        _thread.interrupt_main()
        assert cancel.wait(5)
        time.sleep(0.4)  # the step it was in
        ended.append("ended")
        return "result"

    assert cli._background(work) == "result" and ended == ["ended"]
