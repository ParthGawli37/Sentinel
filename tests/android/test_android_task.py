"""A scripted model tests an app on a (fake) emulator end to end."""

from pathlib import Path

import pytest

from sentinel.adapters.android import AdbClient
from sentinel.core.errors import ConfigError
from sentinel.llm import FakeLLM, LLMClient
from sentinel.llm.fake import call
from sentinel.policy import EnvClass, Permission
from sentinel.ports import HeadlessApprovalPort, ProgressSink, RecordingProgressSink
from sentinel.reporting import FindingStore
from sentinel.services import ProjectService, TaskService
from sentinel.tools import ScreenTracker, Toolkit, android_tools, common_tools, finish_tool
from sentinel.workspace import Project
from sentinel.workspace.knowledge import KnowledgeStore
from tests.android.fake_adb import FakeAdb


@pytest.fixture
def android_home(tmp_path: Path) -> Path:
    apk = tmp_path / "notes.apk"
    apk.write_bytes(b"PK")
    projects = ProjectService(tmp_path)
    projects.create("notes")
    projects.add_target(
        "notes", name="app", url="android://com.example.notes", env=EnvClass.LOCAL, apk=str(apk)
    )
    with pytest.raises(ConfigError, match="APK not found"):
        projects.add_target(
            "notes", name="x", url="android://x", env=EnvClass.LOCAL, apk="nope.apk"
        )
    return tmp_path


def _tasks(home: Path, llm: FakeLLM, fake: FakeAdb) -> TaskService:
    def tools(project: Project) -> Toolkit:
        screen = ScreenTracker()
        knowledge = KnowledgeStore(project.db)
        adb = AdbClient(adb="adb", run=fake)
        return Toolkit(
            [
                *android_tools(
                    adb, project.profile.targets, knowledge, screen, settle=lambda: None
                ),
                *common_tools(screen, knowledge, FindingStore(project.db)),
                finish_tool(),
            ]
        )

    def factory(_s: ProgressSink) -> LLMClient:
        return llm

    return TaskService(home, llm=factory, tools=tools)


def test_android_login_crash_is_found_with_evidence(android_home: Path) -> None:
    llm = FakeLLM(
        [
            "1. install\n2. launch\n3. log in\n4. check",
            call("android_install"),
            call("android_launch", app="app"),
            call(
                "android_type",
                element="a2",
                label="email",
                why="sign in",
                text="qa@example.com",
            ),
            call(
                "android_type",
                element="a3",
                label="Password",
                why="sign in",
                text="secret1",
            ),
            call("android_tap", element="a4", label="LOG IN", why="sign in"),
            call(
                "record_finding",
                title="App crashes on login",
                severity="critical",
                description="Tapping LOG IN crashes the app (NullPointerException).",
                expected="Home screen",
                actual="FATAL EXCEPTION in logcat",
            ),
            call("android_key", key="back"),
            call("android_swipe", direction="up"),
            call("android_screen"),
            call("finish", summary="Login crashes.", passed=False),
        ]
    )
    fake = FakeAdb()
    tasks = _tasks(android_home, llm, fake)
    result = tasks.run(
        "notes", "Test login", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert result.status.value == "done" and result.passed is False and result.findings == 1
    detail = tasks.detail("notes", result.task_id)
    tap = next(s for s in detail.steps if s.tool == "android_tap")
    assert not tap.ok and "APP CRASHED" in tap.observation
    finding = detail.findings[0]
    assert finding.url == "android://com.example.notes" and finding.evidence_ids
    assert {e.kind for e in detail.evidence} >= {"screenshot", "screen_state", "tool_call"}
    assert ["install", "-r", "-g", str(android_home / "notes.apk")] in fake.calls


def test_android_actions_ask_on_staging_and_honour_grants(android_home: Path) -> None:
    ProjectService(android_home).add_target(
        "notes", name="app", url="android://com.example.notes", env=EnvClass.STAGING
    )
    llm = FakeLLM(
        [
            "plan",
            call("android_launch"),
            call("android_install"),
            call("finish", summary="s", passed=True),
        ]
    )
    approvals = HeadlessApprovalPort()
    tasks = _tasks(android_home, llm, FakeAdb())
    result = tasks.run("notes", "x", approvals=approvals, sink=RecordingProgressSink())
    steps = tasks.detail("notes", result.task_id).steps
    assert [s.decision for s in steps[:2]] == ["deny", "deny"]
    assert approvals.requests[0].target == "android://com.example.notes"

    llm2 = FakeLLM(["plan", call("android_install"), call("finish", summary="s", passed=True)])
    result2 = _tasks(android_home, llm2, FakeAdb()).run(
        "notes",
        "x",
        approvals=HeadlessApprovalPort(),
        sink=RecordingProgressSink(),
        grants=[Permission.EXECUTE],
    )
    step = _tasks(android_home, llm2, FakeAdb()).detail("notes", result2.task_id).steps[0]
    assert step.decision == "allow" and not step.ok and "no APK" in step.observation


def test_unknown_android_target(android_home: Path) -> None:
    llm = FakeLLM(
        ["plan", call("android_launch", app="nope"), call("finish", summary="s", passed=True)]
    )
    tasks = _tasks(android_home, llm, FakeAdb())
    result = tasks.run("notes", "x", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink())
    step = tasks.detail("notes", result.task_id).steps[0]
    assert step.decision == "deny"  # android://unknown is unclassified, so it is refused


def test_android_taps_save_locators_and_a_replay_heals(
    android_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-030: the LOG IN button is found again by its text when its class changes."""
    from sentinel.workspace.locators import LocatorStore
    from tests.android import fake_adb

    def tools(project: Project) -> Toolkit:
        screen = ScreenTracker()
        knowledge = KnowledgeStore(project.db)
        adb = AdbClient(adb="adb", run=fake)
        return Toolkit(
            [
                *android_tools(
                    adb,
                    project.profile.targets,
                    knowledge,
                    screen,
                    settle=lambda: None,
                    locators=LocatorStore(project.db),
                ),
                finish_tool(),
            ]
        )

    llm = FakeLLM(
        [
            "1. launch\n2. log in",
            call("android_launch", app="app"),
            call("android_tap", element="a4", label="LOG IN", why="sign in"),
            call("finish", summary="Tapped.", passed=True),
        ]
    )
    fake = FakeAdb(crash_after_login=False)
    tasks = TaskService(android_home, llm=lambda _s: llm, tools=tools)
    run = tasks.run(
        "notes", "Log in", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    tap = next(s for s in tasks.detail("notes", run.task_id).steps if s.tool == "android_tap")
    assert 'Locators used: {"element":{"role":"Button:LOG IN","text":"LOG IN"}}' in tap.observation

    old = 'text="LOG IN" class="android.widget.Button"'
    monkeypatch.setattr(
        fake_adb,
        "LOGIN_XML",
        fake_adb.LOGIN_XML.replace(old, old.replace("Button", "MaterialButton")),
    )
    healed = tasks.replay(
        "notes", run.task_id, approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert healed.completed and "1 step(s) healed" in healed.summary, healed.summary
