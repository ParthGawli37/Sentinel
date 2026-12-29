"""ADR-036: steps typed in order are done now, in that order, as one task."""

from __future__ import annotations

from pathlib import Path

from sentinel.llm import FakeLLM
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import ApprovalRequest, RecordingProgressSink
from sentinel.services.chat import ordered_steps
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import ProjectProfile, ProjectStore, Target
from tests.headless.test_roles_and_guide import SITE, _build, _Yes

ASKED = (
    "open 3 tickboxes link , login and select Smoke Society , the pick ABC CHSL ,   then "
    "search and select a society with Demo in name"
)


def test_steps_in_a_sentence_are_found_in_order() -> None:
    assert ordered_steps(ASKED) == [
        "open 3 tickboxes link",
        "login",
        "select Smoke Society",
        "pick ABC CHSL",
        "search",
        "select a society with Demo in name",
    ]
    assert ordered_steps("login as tenant then open complaints") == [
        "login as tenant",
        "open complaints",
    ]
    for not_steps in (
        "check login and logout",  # starts with a check: a test to write, not steps
        "pls check bill generation for A-101 as society manager",
        "explore login, then cart",
        "test login and cart on autopilot",
        "open billing, then select A-101 on its own",
        "is the password saved?",
        "show me the browser",
        "/auto login, cart",
    ):
        assert ordered_steps(not_steps) == [], not_steps


class _Note(_Yes):
    def __init__(self) -> None:
        self.asked: list[ApprovalRequest] = []

    def request(self, request: ApprovalRequest):  # type: ignore[no-untyped-def]
        self.asked.append(request)
        return super().request(request)


def _sites(home: Path) -> None:
    store = ProjectStore(home)
    for name, url in (("alpha", "https://alpha.test/"), ("beta", "https://beta.test/")):
        store.create(
            ProjectProfile(name=name, targets=[Target(name="d", url=url, env=EnvClass.STAGING)])
        )
    store.create(
        ProjectProfile(
            name="web",
            targets=[
                Target(
                    name="default",
                    url=SITE + "/login",
                    env=EnvClass.STAGING,
                    kind_confirmed=True,
                )
            ],
        )
    )


def _run_llm() -> FakeLLM:
    return FakeLLM(
        [
            "plan",
            call("browser_open", url=SITE + "/login"),
            call("finish", summary="Demo Sunrise is picked.", passed=True),
        ]  # type: ignore[list-item]
    )


def test_typed_steps_with_no_project_open_the_numbered_site_and_run_once(
    tmp_path: Path,
) -> None:
    _sites(tmp_path)
    llm = _run_llm()
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("")
    yes = _Note()
    reply = chat.turn(session, ASKED, approvals=yes, sink=RecordingProgressSink())
    assert session.project == "web"
    assert [a.action for a in yes.asked] == ["do these steps in order"]
    assert yes.asked[0].target.startswith(f"1. Open {SITE}/login; 2. Log in with the saved")
    task = str(llm.requests[0][-1].content)  # the planner sees the steps, in order
    assert "Do exactly these steps, in this order" in task
    assert task.index("Smoke Society") < task.index("ABC CHSL") < task.index("Demo in name")
    assert "passed" in reply.text and reply.task_id


def test_steps_before_a_site_is_known_wait_for_the_pick(tmp_path: Path) -> None:
    _sites(tmp_path)
    llm = _run_llm()
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("")
    yes = _Note()
    sink = RecordingProgressSink()
    asked = "login, select Smoke Society, then search Demo"
    reply = chat.turn(session, asked, approvals=yes, sink=sink)
    assert reply.text.startswith("Which site should I do these steps on?")
    assert not yes.asked and not llm.requests
    done = chat.turn(session, "/open web", approvals=yes, sink=sink)
    assert [a.action for a in yes.asked] == ["do these steps in order"]
    assert done.task_id and session.pending_request == ""


def test_model_never_turns_steps_into_a_hands_off_run(tmp_path: Path) -> None:
    _sites(tmp_path)
    llm = FakeLLM(
        [
            '{"type": "command", "command": "/auto open site, pick X", "why": "w"}',
            "plan",
            call("finish", summary="ok", passed=True),
        ]  # type: ignore[list-item]
    )
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("web")
    yes = _Note()
    reply = chat.turn(
        session, "go and pick society X for me", approvals=yes, sink=RecordingProgressSink()
    )
    assert [a.action for a in yes.asked] == ["run this task"]
    assert reply.task_id


def test_typed_steps_with_the_project_open_are_not_taken_for_a_login(tmp_path: Path) -> None:
    _sites(tmp_path)
    llm = _run_llm()
    chat = _build(tmp_path, llm, MemoryKeyStore(), [])
    session = chat.start("web")
    yes = _Note()
    reply = chat.turn(
        session,
        ASKED.replace("open 3 tickboxes link", "open the forum link"),
        approvals=yes,
        sink=RecordingProgressSink(),
    )
    assert session.project == "web"  # "forum" fits no saved site: stay, no guessing
    assert yes.asked[0].target.startswith("1. open the forum link; 2. Log in")
    assert [a.action for a in yes.asked] == ["do these steps in order"]
    assert reply.task_id
