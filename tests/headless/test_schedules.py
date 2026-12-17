"""Headless counterparts of `sentinel schedule ...` and `sentinel watch`."""

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sentinel.adapters.api.http import HttpAdapter
from sentinel.core.errors import ConfigError, ProviderError
from sentinel.history.schedules import MAX_FAILURES
from sentinel.llm import FakeLLM, LLMClient, Message, ToolSchema
from sentinel.llm.fake import call
from sentinel.policy import Permission
from sentinel.ports import ProgressSink, RecordingProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services import ScheduleService, TaskService
from sentinel.tools import Toolkit, finish_tool, http_get_tool


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def _service(home: Path, http: HttpAdapter, llm: LLMClient, clock: Clock) -> ScheduleService:
    def factory(_s: ProgressSink) -> LLMClient:
        return llm

    tasks = TaskService(
        home, llm=factory, tools=lambda _p: Toolkit([http_get_tool(http), finish_tool()])
    )
    return ScheduleService(home, tasks, clock=clock)


def _llm(runs: int) -> FakeLLM:
    replies: list[object] = []
    for _ in range(runs):
        replies += [
            "plan",
            call("http_get", url="https://demo.test/"),
            call("finish", summary="ok", passed=True),
        ]
    return FakeLLM(replies)  # type: ignore[arg-type]


def test_schedule_runs_when_due_and_reschedules(home: Path, http: HttpAdapter) -> None:
    clock = Clock()
    svc = _service(home, http, _llm(2), clock)
    s = svc.add("demo", "check home", every_minutes=60, grants=[Permission.READ])
    assert s.grants == ["read"] and s.next_run == clock.now
    sink = RecordingProgressSink()

    runs = svc.run_due(sink, CancellationToken())
    assert [(r.status, r.passed) for r in runs] == [("done", True)]
    assert runs[0].report is None  # this TaskService has no reporter
    assert svc.run_due(sink, CancellationToken()) == []  # not due again yet

    clock.now += timedelta(minutes=61)
    assert len(svc.run_due(sink, CancellationToken())) == 1
    listed = svc.list("demo")["demo"][0]
    assert listed.last_status == "done" and listed.failures == 0
    assert listed.next_run == clock.now + timedelta(minutes=60)
    kinds = [e.kind for e in sink.events]
    assert kinds.count("watch.run") == 2 and kinds.count("watch.done") == 2


class _Down:
    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
        raise ProviderError("rate limited")


def test_repeated_failures_pause_the_schedule(home: Path, http: HttpAdapter) -> None:
    clock = Clock()
    svc = _service(home, http, _Down(), clock)  # type: ignore[arg-type]
    s = svc.add("demo", "check", every_minutes=5)
    sink = RecordingProgressSink()
    for _ in range(MAX_FAILURES):
        runs = svc.run_due(sink, CancellationToken())
        assert runs[0].status == "failed"
        clock.now += timedelta(minutes=6)
    assert not svc.list("demo")["demo"][0].enabled
    assert sink.events[-1].data["paused"] is True
    assert svc.run_due(sink, CancellationToken()) == []
    assert svc.set_enabled("demo", s.id, True).failures == 0


def test_config_error_is_a_failed_run(home: Path, http: HttpAdapter) -> None:
    clock = Clock()

    def factory(_s: ProgressSink) -> LLMClient:
        raise ConfigError("No model is set up yet.")

    tasks = TaskService(home, llm=factory, tools=lambda _p: Toolkit([finish_tool()]))
    svc = ScheduleService(home, tasks, clock=clock)
    svc.add("demo", "check", every_minutes=5)
    run = svc.run_due(RecordingProgressSink(), CancellationToken())[0]
    assert run.status == "failed" and "No model" in run.error


def test_validation_list_remove_and_cancel(home: Path, http: HttpAdapter) -> None:
    clock = Clock()
    svc = _service(home, http, _llm(1), clock)
    with pytest.raises(ConfigError, match="5 minutes"):
        svc.add("demo", "x", every_minutes=1)
    s = svc.add("demo", "x", every_minutes=10)
    assert list(svc.list()) == ["demo"]
    token = CancellationToken()
    token.cancel()
    assert svc.run_due(RecordingProgressSink(), token) == []
    svc.remove("demo", s.id)
    assert svc.list("demo") == {"demo": []}


def test_watch_recovers_then_runs_until_stopped(home: Path, http: HttpAdapter) -> None:
    from sentinel.history import HistoryStore, TaskStatus
    from sentinel.workspace import ProjectStore

    project = ProjectStore(home).open("demo")
    h = HistoryStore(project.db, project.log_dir)
    h.create_task("task_crashed", "left running")
    h.update("task_crashed", status=TaskStatus.EXECUTING)
    project.close()

    clock = Clock()
    svc = _service(home, http, _llm(1), clock)
    svc.add("demo", "check home", every_minutes=60)
    sink = RecordingProgressSink()
    stop = threading.Event()

    class StopAfterRun(RecordingProgressSink):
        def publish(self, event):  # type: ignore[no-untyped-def]
            sink.publish(event)
            if event.kind == "watch.done":
                stop.set()

    count = svc.watch(StopAfterRun(), stop, poll_seconds=0.01)
    assert count == 1
    kinds = [e.kind for e in sink.events]
    assert kinds[0] == "watch.recovered" and "watch.done" in kinds


def test_watch_refreshes_summary_after_each_run(home: Path, http: HttpAdapter) -> None:
    from sentinel.core.errors import NotFoundError

    def factory(_s: ProgressSink) -> LLMClient:
        return _llm(1)

    tasks = TaskService(
        home, llm=factory, tools=lambda _p: Toolkit([http_get_tool(http), finish_tool()])
    )
    seen: list[str] = []

    def on_run(project: str) -> None:
        seen.append(project)
        raise NotFoundError("summary broke")

    svc = ScheduleService(home, tasks, clock=Clock(), on_run=on_run)
    svc.add("demo", "check", every_minutes=60)
    sink = RecordingProgressSink()
    assert len(svc.run_due(sink, CancellationToken())) == 1
    assert seen == ["demo"]
    assert any(e.kind == "watch.summary_failed" for e in sink.events)
