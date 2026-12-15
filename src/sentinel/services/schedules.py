"""ScheduleService: recurring tasks, and the unattended runner behind `sentinel watch`."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.errors import ConfigError, SentinelError
from sentinel.history.schedules import Schedule, ScheduleStore
from sentinel.history.store import TaskStatus
from sentinel.policy.engine import Permission
from sentinel.ports.contracts import ProgressEvent, ProgressSink
from sentinel.ports.headless import HeadlessApprovalPort
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.tasks import TaskService
from sentinel.workspace.profiles import ProjectStore

Clock = Callable[[], datetime]
MIN_INTERVAL = 5


class ScheduledRun(BaseModel):
    project: str
    schedule_id: str
    task_id: str
    status: str
    passed: bool | None
    findings: int
    report: str | None
    error: str = ""


class ScheduleService:
    def __init__(
        self,
        home: Path,
        tasks: TaskService,
        *,
        clock: Clock = lambda: datetime.now(UTC),
        on_run: Callable[[str], None] | None = None,
    ) -> None:
        """``on_run(project)`` runs after each scheduled run, e.g. to refresh the summary."""
        self._projects = ProjectStore(home)
        self._tasks = tasks
        self._clock = clock
        self._on_run = on_run

    def add(
        self,
        project_name: str,
        instruction: str,
        *,
        every_minutes: int,
        grants: list[Permission] | None = None,
        max_steps: int = 25,
    ) -> Schedule:
        if every_minutes < MIN_INTERVAL:
            raise ConfigError(f"Run at most every {MIN_INTERVAL} minutes.")
        return self._with(
            project_name,
            lambda s: s.add(
                instruction,
                every_minutes,
                [g.value for g in grants or []],
                max_steps,
                self._clock(),
            ),
        )

    def list(self, project_name: str | None = None) -> dict[str, list[Schedule]]:
        names = [project_name] if project_name else [p.name for p in self._projects.list()]
        return {name: self._with(name, lambda s: s.list()) for name in names}

    def set_enabled(self, project_name: str, sid: str, enabled: bool) -> Schedule:
        return self._with(project_name, lambda s: s.set_enabled(sid, enabled))

    def remove(self, project_name: str, sid: str) -> None:
        self._with(project_name, lambda s: s.remove(sid))

    def run_due(self, sink: ProgressSink, cancel: CancellationToken) -> list[ScheduledRun]:
        """Run every schedule that is due now, one after another, unattended."""
        runs: list[ScheduledRun] = []
        for project in self._projects.list():
            for sch in self._with(project.name, lambda s: s.due(self._clock())):
                if cancel.cancelled:
                    return runs
                runs.append(self._run_one(project.name, sch, sink, cancel))
        return runs

    def watch(
        self,
        sink: ProgressSink,
        stop: threading.Event,
        *,
        poll_seconds: float = 30.0,
        cancel: CancellationToken | None = None,
    ) -> int:
        """Loop until ``stop`` is set: recover crashed tasks once, then run due schedules."""
        cancel = cancel or CancellationToken()
        for project in self._projects.list():
            for task_id in self._tasks.recover(project.name):
                sink.publish(
                    ProgressEvent(kind="watch.recovered", message=f"{project.name}: {task_id}")
                )
        count = 0
        while not stop.is_set():
            count += len(self.run_due(sink, cancel))
            stop.wait(poll_seconds)
        return count

    def _run_one(
        self, project: str, sch: Schedule, sink: ProgressSink, cancel: CancellationToken
    ) -> ScheduledRun:
        sink.publish(ProgressEvent(kind="watch.run", message=f"{project}: {sch.instruction[:80]}"))
        grants = [Permission(g) for g in sch.grants]
        try:
            result = self._tasks.run(
                project,
                sch.instruction,
                approvals=HeadlessApprovalPort(),  # nobody is watching: ask means deny
                sink=sink,
                cancel=cancel,
                grants=grants,
                max_steps=sch.max_steps,
            )
            run = ScheduledRun(
                project=project,
                schedule_id=sch.id,
                task_id=result.task_id,
                status=result.status.value,
                passed=result.passed,
                findings=result.findings,
                report=result.report,
            )
        except SentinelError as exc:
            run = ScheduledRun(
                project=project,
                schedule_id=sch.id,
                task_id="",
                status=TaskStatus.FAILED.value,
                passed=None,
                findings=0,
                report=None,
                error=str(exc),
            )
        if self._on_run is not None:
            try:
                self._on_run(project)
            except SentinelError as exc:
                sink.publish(ProgressEvent(kind="watch.summary_failed", message=str(exc)))
        updated = self._with(
            project,
            lambda s: s.record_run(
                sch.id,
                task_id=run.task_id,
                status=run.status,
                ok=run.status == TaskStatus.DONE.value,
                now=self._clock(),
            ),
        )
        sink.publish(
            ProgressEvent(
                kind="watch.done",
                message=f"{project}: {run.status}, {run.findings} findings"
                + (f" ({run.error})" if run.error else ""),
                data={"report": run.report or "", "paused": not updated.enabled},
            )
        )
        return run

    def _with[T](self, project_name: str, fn: Callable[[ScheduleStore], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(ScheduleStore(project.db))
        finally:
            project.close()
