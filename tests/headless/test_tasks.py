"""Headless counterparts of `sentinel run/status/show/logs/recover` (ADR-001)."""

from pathlib import Path

import pytest

from sentinel.core.errors import NotFoundError, ProviderError
from sentinel.history import TaskStatus
from sentinel.llm import FakeLLM, LLMClient, Message, ToolSchema
from sentinel.llm.fake import call
from sentinel.llm.providers import ModelRoute
from sentinel.policy import Permission
from sentinel.ports import HeadlessApprovalPort, RecordingProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services import ProjectService, ProviderService
from sentinel.services.tasks import TaskService
from sentinel.tools.builtin import finish_tool
from sentinel.tools.contract import Toolkit
from tests.conftest import MakeTasks


def _run(make_tasks: MakeTasks, llm: object, **kw: object):  # type: ignore[no-untyped-def]
    sink = RecordingProgressSink()
    tasks = make_tasks(llm)  # type: ignore[arg-type]
    result = tasks.run(
        "demo",
        "Check the home page loads",
        approvals=HeadlessApprovalPort(),
        sink=sink,
        **kw,  # type: ignore[arg-type]
    )
    return tasks, result, sink


def test_full_run_plans_acts_finishes_with_evidence(make_tasks: MakeTasks) -> None:
    llm = FakeLLM(
        [
            "1. Open the home page\n2. Check it loads",
            call("http_get", url="https://demo.test/"),
            call("finish", summary="Home page loads with a Welcome heading.", passed=True),
        ]
    )
    tasks, result, sink = _run(make_tasks, llm)
    assert result.status is TaskStatus.DONE and result.passed is True and result.steps == 2
    kinds = [e.kind for e in sink.events]
    assert kinds[:2] == ["task.planning", "task.plan"] and kinds[-1] == "task.finished"

    detail = tasks.detail("demo", result.task_id)
    assert detail.task.plan.startswith("1. Open")
    assert [s.tool for s in detail.steps] == ["http_get", "finish"]
    assert {e.kind for e in detail.evidence} == {"tool_call", "http_response"}
    assert all(set(s.evidence_ids) <= {e.id for e in detail.evidence} for s in detail.steps)
    assert tasks.list("demo")[0].id == result.task_id
    log_kinds = [e["kind"] for e in tasks.log("demo", result.task_id)]
    assert "step.finished" in log_kinds and log_kinds[-1] == "task.finished"
    # The model saw the observation of its tool call.
    tool_msgs = [m for m in llm.requests[-1] if m.role == "tool"]
    assert "HTTP 200" in tool_msgs[0].content


def test_unlisted_target_is_denied_headless(make_tasks: MakeTasks) -> None:
    llm = FakeLLM(
        [
            "plan",
            call("http_get", url="https://somewhere-else.test/"),
            call("finish", summary="Could not reach it.", passed=False),
        ]
    )
    tasks, result, _ = _run(make_tasks, llm)
    assert result.passed is False
    step = tasks.detail("demo", result.task_id).steps[0]
    assert step.decision == "deny" and not step.ok


def test_grants_allow_and_text_replies_are_nudged(make_tasks: MakeTasks) -> None:
    llm = FakeLLM(
        [
            "plan",
            "I will now look.",
            [call("http_get", url="https://other.test/")],
            call("finish", summary="ok", passed=True),
        ]
    )
    _, result, _ = _run(make_tasks, llm, grants=[Permission.READ])
    assert result.status is TaskStatus.DONE


def test_bad_json_arguments_are_reported_back(make_tasks: MakeTasks) -> None:
    from sentinel.llm import ToolCall

    llm = FakeLLM(
        [
            "plan",
            ToolCall(id="c", name="http_get", arguments="{oops"),
            call("finish", summary="s", passed=True),
        ]
    )
    _, result, _ = _run(make_tasks, llm)
    assert result.status is TaskStatus.DONE
    assert "Invalid JSON" in llm.requests[2][-1].content


def test_step_limit_cancel_and_empty_reply(make_tasks: MakeTasks) -> None:
    looping = FakeLLM(["plan"] + [call("http_get", url="https://demo.test/")] * 5)
    _, result, _ = _run(make_tasks, looping, max_steps=3)
    assert result.status is TaskStatus.FAILED and "3 steps" in result.summary

    token = CancellationToken()
    token.cancel("user stop")
    _, result, _ = _run(make_tasks, FakeLLM(["plan"]), cancel=token)
    assert result.status is TaskStatus.CANCELLED and result.summary == "user stop"

    _, result, _ = _run(make_tasks, FakeLLM(["plan", ""]))
    assert result.status is TaskStatus.FAILED


class _Down:
    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> object:
        raise ProviderError("no key")


def test_provider_failure_fails_the_task(make_tasks: MakeTasks) -> None:
    _, result, _ = _run(make_tasks, _Down())
    assert result.status is TaskStatus.FAILED and "no key" in result.summary


def test_recover_and_missing_project(make_tasks: MakeTasks, home: Path) -> None:
    tasks = make_tasks(FakeLLM([]))
    assert tasks.recover("demo") == []
    with pytest.raises(NotFoundError):
        tasks.list("missing")


def test_planner_model_writes_the_plan_and_actor_runs_the_steps(home: Path) -> None:
    planner = FakeLLM(["1. open home page"])
    actor = FakeLLM([call("finish", summary="ok", passed=True)])
    tasks = TaskService(
        home,
        llm=lambda _s: actor,
        planner=lambda _s: planner,
        tools=lambda _p: Toolkit([finish_tool()]),
    )
    result = tasks.run("demo", "x", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink())
    assert result.status is TaskStatus.DONE
    assert len(planner.requests) == 1
    assert len(actor.requests) == 1
    assert "1. open home page" in [m.content for m in actor.requests[0]]


def test_planner_role_falls_back_to_actor(tmp_path: Path) -> None:
    providers = ProviderService(tmp_path, {})
    used: list[str] = []

    def factory(route: ModelRoute, _last: bool) -> LLMClient:
        used.append(str(route))
        return FakeLLM([])

    providers.set_routes("actor", ["nim:actor-model"])
    providers.router("planner", factory=factory)
    providers.set_routes("planner", ["nim:planner-model"])
    providers.router("planner", factory=factory)  # the actor's model is its backup
    assert used == ["nim:actor-model", "nim:planner-model", "nim:actor-model"]


def test_a_repeated_call_gets_a_loop_note(make_tasks: MakeTasks) -> None:
    same = call("http_get", url="https://demo.test/")
    llm = FakeLLM(["plan", same, same, same, call("finish", summary="stuck", passed=False)])
    _run(make_tasks, llm)
    tool_messages = [m for m in llm.requests[-1] if m.role == "tool"]
    assert "going round in a loop" not in (tool_messages[1].content or "")
    assert "exactly this call 3 times" in (tool_messages[2].content or "")


def test_a_call_that_failed_twice_or_repeats_too_often_is_not_run_again(
    make_tasks: MakeTasks,
) -> None:
    bad = call("http_get", url="https://elsewhere.test/")  # denied each time
    llm = FakeLLM(["plan", bad, bad, bad, call("finish", summary="blocked", passed=False)])
    tasks, result, sink = _run(make_tasks, llm)
    tool_messages = [m for m in llm.requests[-1] if m.role == "tool"]
    assert "Not run by Sentinel" in (tool_messages[2].content or "")
    assert len(tasks.detail("demo", result.task_id).steps) == 3  # 2 runs + finish
    assert any("Not run by Sentinel" in e.message for e in sink.events)


def test_the_apps_own_api_host_takes_the_site_class(tmp_path: Path) -> None:
    from sentinel.policy import EnvClass
    from sentinel.services.tasks import _classifier  # pyright: ignore[reportPrivateUsage]
    from sentinel.workspace import ProjectStore
    from sentinel.workspace.knowledge import KnowledgeStore
    from sentinel.workspace.profiles import same_app

    assert same_app("api.stg.bluebird-shop.in", "bluebird-staging.web.app")
    assert not same_app("www.google-analytics.com", "bluebird-staging.web.app")
    ProjectService(tmp_path).create("shop", url="https://bluebird-staging.web.app")
    project = ProjectStore(tmp_path).open("shop")
    try:
        classify = _classifier(project)
        api = "https://api.stg.bluebird-shop.in/v1/stores/current"
        assert classify(api) is EnvClass.UNCLASSIFIED  # not seen yet
        KnowledgeStore(project.db).record_api_hosts(
            "https://bluebird-staging.web.app/app/stores",
            ["api.stg.bluebird-shop.in", "www.google-analytics.com"],
        )
        assert classify(api) is EnvClass.STAGING
        assert classify("https://www.google-analytics.com/x") is EnvClass.UNCLASSIFIED
    finally:
        project.close()


def test_a_run_reads_plainly_on_screen(make_tasks: MakeTasks) -> None:
    """ADR-026: rendered with the CLI sink, a recorded run shows no tool names, element
    numbers, evidence IDs or JSON; every step has a plain sentence."""
    import io

    from rich.console import Console

    from sentinel.interfaces.cli.ports import ConsoleProgressSink

    llm = FakeLLM(
        [
            "1. Open the page",
            call("http_get", url="https://demo.test/"),
            call("http_get", url="https://elsewhere.test/"),
            call("finish", summary="Page loads.", passed=True),
        ]
    )
    sink = RecordingProgressSink()
    make_tasks(llm).run("demo", "Check", approvals=HeadlessApprovalPort(), sink=sink)
    started = [e for e in sink.events if e.kind == "step.started"]
    finished = [e for e in sink.events if e.kind == "step.finished"]
    assert [e.data["plain"] for e in started] == [
        "Fetch https://demo.test/",
        "Fetch https://elsewhere.test/",
        "Finish and report",
    ]
    assert finished[0].data["outcome"] == "done"
    assert str(finished[1].data["outcome"]).startswith("skipped:")
    out = io.StringIO()
    screen = ConsoleProgressSink(Console(file=out, width=200))
    for event in sink.events:
        screen.publish(event)
    text = out.getvalue()
    assert "http_get" not in text and "ev_" not in text and "{" not in text


def test_esc_during_a_batch_of_calls_stops_before_the_next_one(make_tasks: MakeTasks) -> None:
    """The model may send many calls at once; Esc after the first stops the rest."""
    from sentinel.ports import ProgressEvent

    token = CancellationToken()

    class _EscAfterFirst(RecordingProgressSink):
        def publish(self, event: ProgressEvent) -> None:
            super().publish(event)
            if event.kind == "step.finished":
                token.cancel("stopped by a person (Esc)")

    batch = [call("http_get", url="https://demo.test/") for _ in range(3)]
    tasks = make_tasks(FakeLLM(["plan", batch, call("finish", summary="s", passed=True)]))
    result = tasks.run(
        "demo",
        "Check it",
        approvals=HeadlessApprovalPort(),
        sink=_EscAfterFirst(),
        cancel=token,
    )
    assert result.status is TaskStatus.CANCELLED
    assert [s.tool for s in tasks.detail("demo", result.task_id).steps] == ["http_get"]


def test_a_reworded_reason_does_not_hide_a_repeated_action(make_tasks: MakeTasks) -> None:
    """ADR-049: the reason is not part of the loop check, and the model cannot aim by saved
    locators (that is for replays)."""
    again = [
        call("http_get", url="https://demo.test/", why=f"reason {n}", at={}) for n in range(12)
    ]
    llm = FakeLLM(["1. Open the home page", *again, call("finish", summary="Done.", passed=True)])
    tasks, result, sink = _run(make_tasks, llm)
    assert any("skipped: tried the same thing" in str(e.data) for e in sink.events)
    steps = tasks.detail("demo", result.task_id).steps
    assert len([s for s in steps if s.tool == "http_get"]) < 12
    assert not any('"at"' in s.arguments for s in steps)
